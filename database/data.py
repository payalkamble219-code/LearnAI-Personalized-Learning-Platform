import sqlite3
import os
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from utils.config import get_config_value
from database.lesson_content import LESSON_CONTENT

# Allow isolated and deployment environments to select a database file without
# changing source. The default continues to use the project's existing database.
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_configured_db_path = get_config_value("LEARNAI_DB_PATH").strip()
DB_PATH = os.path.abspath(
    _configured_db_path or os.path.join(BASE_DIR, "learning_platform.db")
)
_SCHEMA_READY_PATHS: set[str] = set()
logger = logging.getLogger(__name__)

ACADEMIC_PROGRAMS = ("MCA", "MBA", "BCA", "BBA", "BCom", "BA", "BSc")
LEARNER_CATEGORIES = (
    "current_college_student",
    "graduate_former_student",
    "external_learner",
)
COURSE_TYPES = ("legacy", "academic", "skill")
ADMIN_SESSION_SECONDS = 8 * 60 * 60
_MODULE_XP_MARKER_PREFIX = "__learnai_xp_awarded_module__:"

DEMO_STUDENT_EMAIL = get_config_value("LEARNAI_DEMO_STUDENT_EMAIL").strip().lower()
DEMO_STUDENT_PASSWORD = get_config_value("LEARNAI_DEMO_STUDENT_PASSWORD")
DEMO_PARENT_EMAIL = get_config_value("LEARNAI_DEMO_PARENT_EMAIL").strip().lower()
DEMO_PARENT_PASSWORD = get_config_value("LEARNAI_DEMO_PARENT_PASSWORD")
DEMO_TEACHER_EMAIL = get_config_value("LEARNAI_DEMO_TEACHER_EMAIL").strip().lower()
DEMO_TEACHER_PASSWORD = get_config_value("LEARNAI_DEMO_TEACHER_PASSWORD")


def _read_module_progress(raw_value: str | None) -> tuple[list[int], set[int]]:
    """Read legacy completion lists and the optional per-module XP markers."""
    stored_values = json.loads(raw_value) if raw_value else []
    if not isinstance(stored_values, list):
        raise ValueError("Stored module progress must be a list.")

    completed_ids = []
    awarded_ids = set()
    for value in stored_values:
        if isinstance(value, int) and not isinstance(value, bool):
            completed_ids.append(value)
        elif isinstance(value, str) and value.startswith(_MODULE_XP_MARKER_PREFIX):
            try:
                awarded_ids.add(int(value[len(_MODULE_XP_MARKER_PREFIX):]))
            except ValueError as error:
                raise ValueError("Stored module XP marker is invalid.") from error
        else:
            raise ValueError("Stored module progress contains an invalid entry.")
    return completed_ids, awarded_ids


def _write_module_progress(completed_ids: list[int], awarded_ids: set[int]) -> str:
    stored_values = list(completed_ids)
    stored_values.extend(
        f"{_MODULE_XP_MARKER_PREFIX}{module_id}"
        for module_id in sorted(awarded_ids)
    )
    return json.dumps(stored_values)


def _course_progress_detail(
    cursor,
    student_id: int,
    course_id: int,
    modules: list[dict],
    completed_module_ids: list[int],
) -> dict:
    """Single-query progress breakdown for modules AND academic topics."""
    cursor.execute("""
        SELECT COUNT(t.id),
               COALESCE(SUM(CASE WHEN progress.completed = 1 THEN 1 ELSE 0 END), 0)
        FROM course_chapters chapter
        JOIN course_topics t ON t.chapter_id = chapter.id AND t.is_active = 1
        LEFT JOIN topic_progress progress
          ON progress.topic_id = t.id AND progress.student_id = ?
        WHERE chapter.course_id = ? AND chapter.is_active = 1
    """, (student_id, course_id))
    topic_total, completed_topic_count = cursor.fetchone()
    module_ids = {module["id"] for module in modules}
    completed_module_count = sum(
        module_id in module_ids for module_id in completed_module_ids
    )
    total_units = len(module_ids) + topic_total
    completed_units = completed_module_count + completed_topic_count
    return {
        "progress_pct": round(completed_units * 100 / total_units) if total_units else 0,
        "topic_total": topic_total,
        "topic_completed": completed_topic_count,
        "module_total": len(module_ids),
        "module_completed": completed_module_count,
    }


def _calculate_course_progress(
    cursor,
    student_id: int,
    course_id: int,
    modules: list[dict],
    completed_module_ids: list[int],
) -> int:
    return _course_progress_detail(
        cursor, student_id, course_id, modules, completed_module_ids
    )["progress_pct"]


def _iter_enrollment_progress(cursor, course_ids=None):
    """Yield (student_id, course_id, progress_pct) computed from real records.

    Uses _calculate_course_progress so stored enrollments.progress_pct cache
    values are never trusted for reporting.
    """
    query = """
        SELECT e.student_id, e.course_id, e.completed_modules, c.modules_json
        FROM enrollments e
        JOIN courses c ON c.id = e.course_id
    """
    params = []
    if course_ids is not None:
        ids = list(course_ids)
        if not ids:
            return
        query += " WHERE e.course_id IN (%s)" % ",".join("?" for _ in ids)
        params.extend(ids)
    rows = cursor.execute(query, params).fetchall()
    for student_id, course_id, completed_raw, modules_raw in rows:
        modules = json.loads(modules_raw or "[]")
        completed_ids, _ = _read_module_progress(completed_raw)
        yield (
            student_id,
            course_id,
            _calculate_course_progress(
                cursor, student_id, course_id, modules, completed_ids
            ),
        )


def _db_backend() -> str:
    """Return the configured database backend: 'sqlite' (default) or 'postgres'."""
    backend = get_config_value("LEARNAI_DB_BACKEND", "sqlite").strip().lower()
    return backend if backend in ("sqlite", "postgres") else "sqlite"


def _table_column_names(cursor, table_name: str) -> list:
    """Return column names for table_name on the active backend.

    SQLite uses PRAGMA table_info; PostgreSQL uses information_schema.
    """
    if _db_backend() == "postgres":
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ? "
            "ORDER BY ordinal_position",
            (table_name,),
        )
        return [row[0] for row in cursor.fetchall()]
    cursor.execute(f"PRAGMA table_info({table_name})")
    return [row[1] for row in cursor.fetchall()]


def _table_exists(cursor, table_name: str) -> bool:
    """Backend-aware table existence check (sqlite_master / information_schema)."""
    if _db_backend() == "postgres":
        row = cursor.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = ? LIMIT 1",
            (table_name,),
        ).fetchone()
        return row is not None
    row = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_schema_sql(cursor, table_name: str):
    """Return schema text for substring checks ('completed' status probe).

    SQLite returns the CREATE TABLE sql; PostgreSQL concatenates CHECK
    constraint definitions (which contain the same literal values).
    """
    if _db_backend() == "postgres":
        row = cursor.execute(
            "SELECT string_agg(pg_get_constraintdef(oid), ' ') "
            "FROM pg_constraint WHERE conrelid = "
            "(SELECT oid FROM pg_class WHERE relname = ? "
            "AND relnamespace = 'public'::regnamespace) "
            "AND contype = 'c'",
            (table_name,),
        ).fetchone()
        return row[0] if row else None
    row = cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row[0] if row else None


def get_connection():
    if _db_backend() == "postgres":
        # PostgreSQL path (Phase 4): placeholder translation, RETURNING-id
        # lastrowid emulation, INSERT OR IGNORE/COLLATE/BEGIN translation,
        # information_schema helpers and psycopg->sqlite3 error mapping.
        # Schema must be applied via database/migrations/pg_schema.sql.
        from database.pg import get_pooled_wrapped_pg_connection

        return get_pooled_wrapped_pg_connection()
    from database.maintenance import GuardedSQLiteConnection

    conn = sqlite3.connect(DB_PATH, timeout=10.0,
                           factory=GuardedSQLiteConnection)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


_PASSWORD_HASH_ITERATIONS = 210_000
_PBKDF2_PREFIX = "pbkdf2_sha256$"


def hash_password(password: str) -> str:
    """Hashes a password with PBKDF2-HMAC-SHA256 and a random salt."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        _PASSWORD_HASH_ITERATIONS,
    ).hex()
    return f"{_PBKDF2_PREFIX}{_PASSWORD_HASH_ITERATIONS}${salt}${digest}"


def _is_pbkdf2_hash(stored_password) -> bool:
    return isinstance(stored_password, str) and stored_password.startswith(
        _PBKDF2_PREFIX
    )


def _verify_pbkdf2_password(plain_password: str, stored_password: str) -> bool:
    try:
        algorithm, raw_iterations, salt, expected = stored_password.split("$", 3)
        iterations = int(raw_iterations)
        if (
            algorithm != "pbkdf2_sha256"
            or not 1_000 <= iterations <= 5_000_000
            or not re.fullmatch(r"[0-9a-fA-F]{32}", salt)
            or not re.fullmatch(r"[0-9a-fA-F]{64}", expected)
        ):
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256",
            plain_password.encode("utf-8"),
            bytes.fromhex(salt),
            iterations,
        ).hex()
        return hmac.compare_digest(actual, expected.lower())
    except (AttributeError, TypeError, ValueError):
        return False


def verify_password(plain_password: str, stored_password: str) -> bool:
    """Verifies a password. PBKDF2 hashes are checked first; legacy plaintext
    and unsalted SHA-256 values remain accepted so existing accounts keep
    working until they are upgraded on next successful login."""
    if not isinstance(plain_password, str) or not isinstance(stored_password, str):
        return False
    if _is_pbkdf2_hash(stored_password):
        return _verify_pbkdf2_password(plain_password, stored_password)
    if plain_password == stored_password:
        return True
    legacy = hashlib.sha256(plain_password.encode("utf-8")).hexdigest()
    return hmac.compare_digest(legacy, stored_password)


LOGIN_MAX_FAILED_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60
LOGIN_FAILED_WINDOW_SECONDS = 30 * 60


def _ensure_login_attempt_table(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS auth_login_attempts (
            identifier TEXT PRIMARY KEY,
            failed_count INTEGER NOT NULL DEFAULT 0,
            locked_until REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0
        )
    """)


def is_login_locked(identifier: str) -> bool:
    """Return whether an account identifier is in a server-side login cooldown."""
    clean = (identifier or "").strip().lower()
    if not clean:
        return False
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _ensure_login_attempt_table(cursor)
        row = cursor.execute(
            "SELECT failed_count, locked_until, updated_at FROM auth_login_attempts "
            "WHERE identifier = ?", (clean,)
        ).fetchone()
        if not row:
            conn.commit()
            return False
        now = time.time()
        if float(row[1] or 0) > now:
            return True
        if (float(row[2] or 0) + LOGIN_FAILED_WINDOW_SECONDS <= now
                or int(row[0] or 0) >= LOGIN_MAX_FAILED_ATTEMPTS):
            cursor.execute(
                "DELETE FROM auth_login_attempts WHERE identifier = ?", (clean,)
            )
            conn.commit()
        return False
    finally:
        conn.close()


def record_failed_login(identifier: str) -> bool:
    """Increment failed attempts and return True once the identifier is locked."""
    clean = (identifier or "").strip().lower()
    if not clean:
        return False
    now = time.time()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _ensure_login_attempt_table(cursor)
        row = cursor.execute(
            "SELECT failed_count, locked_until, updated_at FROM auth_login_attempts "
            "WHERE identifier = ?", (clean,)
        ).fetchone()
        stale = bool(row and float(row[2] or 0) + LOGIN_FAILED_WINDOW_SECONDS <= now)
        failed_count = (1 if not row or stale else int(row[0] or 0) + 1)
        locked_until = now + LOGIN_LOCKOUT_SECONDS if (
            failed_count >= LOGIN_MAX_FAILED_ATTEMPTS
        ) else 0
        if row:
            cursor.execute(
                "UPDATE auth_login_attempts "
                "SET failed_count = ?, locked_until = ?, updated_at = ? "
                "WHERE identifier = ?",
                (failed_count, locked_until, now, clean),
            )
        else:
            cursor.execute(
                "INSERT INTO auth_login_attempts "
                "(identifier, failed_count, locked_until, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (clean, failed_count, locked_until, now),
            )
        conn.commit()
        return failed_count >= LOGIN_MAX_FAILED_ATTEMPTS
    finally:
        conn.close()


def clear_failed_logins(identifier: str) -> None:
    clean = (identifier or "").strip().lower()
    if not clean:
        return
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _ensure_login_attempt_table(cursor)
        cursor.execute(
            "DELETE FROM auth_login_attempts WHERE identifier = ?", (clean,)
        )
        conn.commit()
    finally:
        conn.close()


def _upgrade_legacy_password_hash(
    table: str, row_id: int, plain_password: str, stored_password: str
) -> None:
    """Re-hash a successfully verified legacy password to PBKDF2."""
    if _is_pbkdf2_hash(stored_password):
        return
    conn = get_connection()
    try:
        conn.execute(
            f"UPDATE {table} SET password = ? WHERE id = ?",
            (hash_password(plain_password), row_id),
        )
        conn.commit()
    finally:
        conn.close()


def _apply_academic_schema_migrations(cursor):
    """Apply additive schema changes for academic and teacher-managed learning."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS academic_programs (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
        )
    """)
    cursor.executemany(
        "INSERT OR IGNORE INTO academic_programs (code, name) VALUES (?, ?)",
        [(program, program) for program in ACADEMIC_PROGRAMS],
    )

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS student_academic_profiles (
            student_id INTEGER PRIMARY KEY,
            learner_category TEXT NOT NULL
                CHECK (learner_category IN (
                    'current_college_student',
                    'graduate_former_student',
                    'external_learner'
                )),
            program_code TEXT,
            academic_year TEXT,
            semester_or_year TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (program_code) REFERENCES academic_programs(code),
            CHECK (
                learner_category != 'external_learner'
                OR (
                    program_code IS NULL
                    AND academic_year IS NULL
                    AND semester_or_year IS NULL
                )
            )
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS teacher_program_permissions (
            teacher_id INTEGER NOT NULL,
            program_code TEXT NOT NULL,
            assigned_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (teacher_id, program_code),
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (program_code) REFERENCES academic_programs(code)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS teacher_course_permissions (
            teacher_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            granted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (teacher_id, course_id),
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_teacher_course_permissions_course
        ON teacher_course_permissions(course_id, teacher_id)
    """)

    course_columns = set(_table_column_names(cursor, "courses"))
    course_migrations = [
        (
            "course_type",
            "TEXT NOT NULL DEFAULT 'legacy' "
            "CHECK (course_type IN ('legacy', 'academic', 'skill'))",
        ),
        ("program_code", "TEXT REFERENCES academic_programs(code)"),
        ("academic_year", "TEXT"),
        ("semester_or_year", "TEXT"),
        ("teacher_id", "INTEGER REFERENCES teachers(id)"),
        (
            "is_active",
            "INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))",
        ),
        ("skill_track", "TEXT"),
        ("publication_status", "TEXT NOT NULL DEFAULT 'published' "
         "CHECK (publication_status IN ('draft', 'published'))"),
        ("learning_objectives", "TEXT NOT NULL DEFAULT ''"),
        ("completion_pct_required", "INTEGER NOT NULL DEFAULT 100 "
         "CHECK (completion_pct_required BETWEEN 1 AND 100)"),
        ("quiz_pass_pct_required", "INTEGER NOT NULL DEFAULT 0 "
         "CHECK (quiz_pass_pct_required BETWEEN 0 AND 100)"),
    ]
    for column_name, column_definition in course_migrations:
        if column_name not in course_columns:
            cursor.execute(
                f"ALTER TABLE courses ADD COLUMN {column_name} {column_definition}"
            )

    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_courses_academic_catalog
        ON courses(course_type, program_code, academic_year, semester_or_year, is_active)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_courses_teacher
        ON courses(teacher_id, is_active)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_teacher_program_permissions_program
        ON teacher_program_permissions(program_code, teacher_id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS course_chapters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            learning_objectives TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_course_chapters_order
        ON course_chapters(course_id, position, id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS course_topics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chapter_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            learning_objectives TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            important_concepts TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (chapter_id) REFERENCES course_chapters(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_course_topics_order
        ON course_topics(chapter_id, position, id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS topic_resources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic_id INTEGER NOT NULL,
            resource_type TEXT NOT NULL
                CHECK (resource_type IN ('link', 'video', 'document', 'reading')),
            title TEXT NOT NULL,
            url TEXT,
            original_filename TEXT,
            mime_type TEXT,
            content BLOB,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (topic_id) REFERENCES course_topics(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_topic_resources_topic
        ON topic_resources(topic_id, id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS topic_quizzes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic_id INTEGER NOT NULL UNIQUE,
            title TEXT NOT NULL,
            passing_pct INTEGER NOT NULL DEFAULT 70
                CHECK (passing_pct BETWEEN 0 AND 100),
            time_limit_minutes INTEGER
                CHECK (time_limit_minutes IS NULL OR time_limit_minutes > 0),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (topic_id) REFERENCES course_topics(id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS topic_quiz_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_id INTEGER NOT NULL,
            prompt TEXT NOT NULL,
            options_json TEXT NOT NULL,
            correct_answer TEXT NOT NULL,
            explanation TEXT NOT NULL DEFAULT '',
            marks INTEGER NOT NULL DEFAULT 1 CHECK (marks > 0),
            position INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (quiz_id) REFERENCES topic_quizzes(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_topic_quiz_questions_order
        ON topic_quiz_questions(quiz_id, position, id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS topic_quiz_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            answers_json TEXT NOT NULL,
            score INTEGER NOT NULL,
            total_marks INTEGER NOT NULL,
            percentage REAL NOT NULL,
            passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
            attempted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (quiz_id) REFERENCES topic_quizzes(id),
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_topic_quiz_attempts_student
        ON topic_quiz_attempts(student_id, quiz_id, attempted_at)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS topic_progress (
            student_id INTEGER NOT NULL,
            topic_id INTEGER NOT NULL,
            completed INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
            completed_at TIMESTAMP,
            PRIMARY KEY (student_id, topic_id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (topic_id) REFERENCES course_topics(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_topic_progress_topic
        ON topic_progress(topic_id, completed)
    """)

    # Remedial learning roadmap (Phase 2b R1) — additive tables only.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS remedial_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            topic_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'lessons_completed')),
            current_level INTEGER NOT NULL DEFAULT 1
                CHECK (current_level BETWEEN 1 AND 3),
            cycle_count INTEGER NOT NULL DEFAULT 0,
            evidence_json TEXT NOT NULL DEFAULT '[]',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (student_id, topic_id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (topic_id) REFERENCES course_topics(id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_remedial_plans_student
        ON remedial_plans(student_id, status)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS remedial_lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL,
            level INTEGER NOT NULL CHECK (level BETWEEN 1 AND 3),
            cycle INTEGER NOT NULL DEFAULT 0,
            title TEXT NOT NULL,
            content_json TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'fallback',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (plan_id, level, cycle),
            FOREIGN KEY (plan_id) REFERENCES remedial_plans(id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS remedial_quizzes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            passing_pct INTEGER NOT NULL DEFAULT 80,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (plan_id) REFERENCES remedial_plans(id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS remedial_quiz_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_id INTEGER NOT NULL,
            prompt TEXT NOT NULL,
            options_json TEXT NOT NULL,
            correct_answer TEXT NOT NULL,
            explanation TEXT NOT NULL DEFAULT '',
            marks INTEGER NOT NULL DEFAULT 1 CHECK (marks > 0),
            position INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (quiz_id) REFERENCES remedial_quizzes(id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS remedial_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quiz_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            answers_json TEXT NOT NULL,
            score INTEGER NOT NULL,
            total_marks INTEGER NOT NULL,
            percentage REAL NOT NULL,
            passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
            attempted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (quiz_id) REFERENCES remedial_quizzes(id),
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # Negative-cache for failed Gemini lesson generations (R4): prevents
    # repeated API calls on every page render during an outage/quota
    # exhaustion. Keyed per plan+level+cycle; stores only a timestamp.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS remedial_gen_cooldowns (
            plan_id INTEGER NOT NULL,
            level INTEGER NOT NULL,
            cycle INTEGER NOT NULL,
            failed_at REAL NOT NULL,
            PRIMARY KEY (plan_id, level, cycle)
        )
    """)

    assignment_columns = set(_table_column_names(cursor, "assignments"))
    if "topic_id" not in assignment_columns:
        cursor.execute(
            "ALTER TABLE assignments ADD COLUMN topic_id INTEGER "
            "REFERENCES course_topics(id)"
        )
    for column_name, definition in (
        ("subject_course", "TEXT NOT NULL DEFAULT ''"),
        ("chapter_topic", "TEXT"),
        ("problem_statement", "TEXT NOT NULL DEFAULT ''"),
        ("detailed_instructions", "TEXT"),
        ("requirements", "TEXT"),
        ("input_dataset", "TEXT"),
        ("expected_output", "TEXT NOT NULL DEFAULT ''"),
        ("programming_language", "TEXT NOT NULL DEFAULT 'Python'"),
        ("max_marks", "INTEGER NOT NULL DEFAULT 100"),
        ("teacher_name", "TEXT"),
        ("late_submissions_enabled", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if column_name not in assignment_columns:
            cursor.execute(
                f"ALTER TABLE assignments ADD COLUMN {column_name} {definition}"
            )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS assignment_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(assignment_id, student_id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_assignment_targets_lookup
        ON assignment_targets(assignment_id, student_id)
    """)
    cursor.execute("""
        UPDATE assignments
        SET subject_course = COALESCE(
                NULLIF(TRIM(subject_course), ''),
                (SELECT c.title FROM courses c WHERE c.id = assignments.course_id),
                ''
            ),
            teacher_name = COALESCE(
                NULLIF(TRIM(teacher_name), ''),
                (SELECT t.name FROM teachers t WHERE t.id = assignments.teacher_id),
                ''
            ),
            problem_statement = COALESCE(
                NULLIF(TRIM(problem_statement), ''), description, ''
            ),
            expected_output = COALESCE(
                NULLIF(TRIM(expected_output), ''),
                'Submit your solution as described in the problem statement.',
                ''
            ),
            chapter_topic = COALESCE(
                chapter_topic,
                (SELECT t.title FROM course_topics t
                 WHERE t.id = assignments.topic_id)
            )
    """)

    submission_columns = set(_table_column_names(cursor, "submissions"))
    if "submission_status" not in submission_columns:
        if "status" in submission_columns:
            cursor.execute(
                "ALTER TABLE submissions RENAME COLUMN status TO submission_status"
            )
        else:
            cursor.execute(
                "ALTER TABLE submissions ADD COLUMN submission_status "
                "TEXT NOT NULL DEFAULT 'Submitted'"
            )
    for column_name, definition in (
        ("submitted_at_timezone", "TEXT"),
        ("is_late", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if column_name not in submission_columns:
            cursor.execute(
                f"ALTER TABLE submissions ADD COLUMN {column_name} {definition}"
            )

    teacher_columns = set(_table_column_names(cursor, "teachers"))
    for column_name, definition in (
        ("profession", "TEXT NOT NULL DEFAULT ''"),
        ("specialization", "TEXT NOT NULL DEFAULT ''"),
        ("experience_years", "INTEGER CHECK (experience_years IS NULL OR experience_years >= 0)"),
    ):
        if column_name not in teacher_columns:
            cursor.execute(
                f"ALTER TABLE teachers ADD COLUMN {column_name} {definition}"
            )

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS question_papers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            topic_label TEXT NOT NULL,
            difficulty TEXT NOT NULL
                CHECK (difficulty IN ('Easy', 'Medium', 'Hard', 'Mixed')),
            total_marks INTEGER NOT NULL DEFAULT 0 CHECK (total_marks >= 0),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved')),
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_question_papers_course
        ON question_papers(course_id, status, id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS paper_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL,
            qtype TEXT NOT NULL
                CHECK (qtype IN ('mcq', 'short', 'long')),
            prompt TEXT NOT NULL,
            options_json TEXT,
            answer_key TEXT,
            model_answer TEXT,
            marks INTEGER NOT NULL DEFAULT 1 CHECK (marks > 0),
            position INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (paper_id) REFERENCES question_papers(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_paper_questions_paper
        ON paper_questions(paper_id, position, id)
    """)

    # Question paper answer submissions (additive only; practice papers,
    # no XP/marks coupling)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS paper_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'submitted'
                CHECK (status IN ('submitted', 'checked')),
            total_awarded REAL,
            total_max REAL,
            feedback TEXT,
            submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            checked_at TIMESTAMP,
            FOREIGN KEY (paper_id) REFERENCES question_papers(id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            UNIQUE(paper_id, student_id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_paper_submissions_paper
        ON paper_submissions(paper_id, status, id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS paper_submission_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            submission_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL,
            student_answer TEXT NOT NULL DEFAULT '',
            awarded_marks REAL,
            teacher_note TEXT,
            FOREIGN KEY (submission_id) REFERENCES paper_submissions(id) ON DELETE CASCADE,
            FOREIGN KEY (question_id) REFERENCES paper_questions(id),
            UNIQUE(submission_id, question_id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_paper_answers_submission
        ON paper_submission_answers(submission_id, question_id)
    """)

    # Final Examination subsystem (additive only; separate from practice
    # papers, topic quizzes, remedial retests and diagnostic quizzes)
    cursor.execute("""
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
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_exam_papers_course
        ON exam_papers(course_id, status, id)
    """)
    cursor.execute("""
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
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_exam_questions_paper
        ON exam_questions(paper_id, position, id)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS exam_gen_cooldowns (
            course_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            failed_at REAL NOT NULL,
            PRIMARY KEY (course_id, kind)
        )
    """)

    # Final Exam attempts (additive only). Results stay hidden until a
    # teacher approves the evaluated submission. attempt_no supports
    # teacher-authorized retakes; every attempt is a separate preserved row.
    cursor.execute("""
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
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_exam_submissions_paper
        ON exam_submissions(paper_id, status, id)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_exam_submissions_student
        ON exam_submissions(student_id, status, id)
    """)
    cursor.execute("""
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
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_exam_answers_submission
        ON exam_submission_answers(submission_id, question_id)
    """)

    # Teacher-authorized Final Exam retakes. At most one unconsumed
    # authorization may exist per student+paper (partial unique index).
    cursor.execute("""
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
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_exam_retake_active
        ON exam_retake_authorizations(paper_id, student_id)
        WHERE consumed_submission_id IS NULL
    """)

    _paper_cols = set(_table_column_names(cursor, "exam_papers"))
    if "duration_minutes" not in _paper_cols:
        cursor.execute(
            "ALTER TABLE exam_papers ADD COLUMN duration_minutes "
            "INTEGER NOT NULL DEFAULT 180 CHECK (duration_minutes > 0)")

    # Timed exam sessions: one draft per student+paper+attempt. The draft
    # row owns started_at/deadline so a page refresh never resets the timer,
    # and autosaved answers survive browser closure. A draft is consumed by
    # submit_exam_attempt (submitted_submission_id) and never overwritten
    # across attempts.
    cursor.execute("""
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
    """)
    cursor.execute("""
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
    """)

    # Exam proctoring signals (additive only): browser-reported session events
    # for teacher review. Events are evidence, never automatic penalties.
    cursor.execute("""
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
    """)
    _proc_cols = set(_table_column_names(cursor, "exam_proctoring_events"))
    if "submission_id" not in _proc_cols:
        cursor.execute(
            "ALTER TABLE exam_proctoring_events "
            "ADD COLUMN submission_id INTEGER "
            "REFERENCES exam_submissions(id)")
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_exam_proctoring_lookup
        ON exam_proctoring_events(paper_id, student_id, id)
    """)

    # Phase 5: AI assignment evaluation (additive only)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS assignment_rubrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id INTEGER NOT NULL UNIQUE,
            rubric_json TEXT NOT NULL,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (assignment_id) REFERENCES assignments(id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS auto_evaluations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            submission_id INTEGER NOT NULL,
            assignment_id INTEGER NOT NULL,
            teacher_id INTEGER NOT NULL,
            eval_type TEXT NOT NULL
                CHECK (eval_type IN ('rubric_ai', 'coding_static')),
            suggested_marks REAL,
            suggested_xp INTEGER,
            max_marks INTEGER,
            confidence TEXT
                CHECK (confidence IN ('high', 'medium', 'low') OR confidence IS NULL),
            reasoning TEXT,
            breakdown_json TEXT,
            input_fingerprint TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected', 'stale')),
            model TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TIMESTAMP,
            approved_xp INTEGER,
            approved_feedback TEXT,
            FOREIGN KEY (submission_id) REFERENCES submissions(id),
            FOREIGN KEY (assignment_id) REFERENCES assignments(id),
            FOREIGN KEY (teacher_id) REFERENCES teachers(id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_auto_evaluations_assignment
        ON auto_evaluations(assignment_id, submission_id, status)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_auto_evaluations_submission
        ON auto_evaluations(submission_id)
    """)


def _migrate_exam_submissions_attempts(conn: sqlite3.Connection) -> None:
    """Rebuild exam_submissions to support numbered retake attempts.

    Existing databases created before retakes have UNIQUE(paper_id,
    student_id) and no attempt_no column. SQLite cannot alter a UNIQUE
    constraint in place, so the table is rebuilt preserving every row
    (each becomes attempt_no = 1) and every child row. Runs with foreign
    keys disabled so the DROP cannot cascade into exam_submission_answers;
    foreign_key_check verifies integrity before commit.
    """
    cursor = conn.cursor()
    columns = set(_table_column_names(cursor, "exam_submissions"))
    if not columns or "attempt_no" in columns:
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor.execute("""
            CREATE TABLE exam_submissions_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                attempt_no INTEGER NOT NULL DEFAULT 1
                    CHECK (attempt_no >= 1),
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
        """)
        cursor.execute("""
            INSERT INTO exam_submissions_new (
                id, paper_id, student_id, attempt_no, status,
                total_awarded, total_max, percentage, result, feedback,
                eval_model, eval_error, submitted_at, evaluated_at,
                approved_at, approved_by
            )
            SELECT id, paper_id, student_id, 1, status,
                   total_awarded, total_max, percentage, result, feedback,
                   eval_model, eval_error, submitted_at, evaluated_at,
                   approved_at, approved_by
            FROM exam_submissions
        """)
        cursor.execute("DROP TABLE exam_submissions")
        cursor.execute(
            "ALTER TABLE exam_submissions_new RENAME TO exam_submissions")
        cursor.execute("""
            CREATE INDEX idx_exam_submissions_paper
            ON exam_submissions(paper_id, status, id)
        """)
        cursor.execute("""
            CREATE INDEX idx_exam_submissions_student
            ON exam_submissions(student_id, status, id)
        """)
        cursor.execute("""
            INSERT OR REPLACE INTO sqlite_sequence (name, seq)
            SELECT 'exam_submissions', COALESCE(MAX(id), 0)
            FROM exam_submissions
        """)
        violations = conn.execute(
            "PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.IntegrityError(
                f"exam_submissions migration left {len(violations)} "
                "foreign-key violations")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def migrate_academic_schema(conn: sqlite3.Connection) -> None:
    """Apply academic schema migrations atomically without seeding legacy records."""
    _migrate_exam_submissions_attempts(conn)
    owns_transaction = not conn.in_transaction
    try:
        if owns_transaction:
            conn.execute("BEGIN IMMEDIATE")
        _apply_academic_schema_migrations(conn.cursor())
        if owns_transaction:
            conn.commit()
    except Exception:
        if owns_transaction:
            conn.rollback()
        raise


_PG_SCHEMA_READY = False


def _ensure_pg_schema() -> None:
    """Verify the PostgreSQL schema exists (applied via pg_schema.sql).

    Runs once per process. Raises a clear error pointing at the migration
    file when the database has not been initialized.
    """
    global _PG_SCHEMA_READY
    if _PG_SCHEMA_READY:
        return
    conn = get_connection()
    try:
        cursor = conn.cursor()
        if not _table_exists(cursor, "students"):
            raise RuntimeError(
                "PostgreSQL schema is not initialized. Apply "
                "database/migrations/pg_schema.sql to DATABASE_URL first."
            )
        _PG_SCHEMA_READY = True
    finally:
        conn.close()


def maintenance_schema_present() -> bool:
    """Return True when the configured database already has the core schema.

    Read-only probe used during maintenance mode to decide whether pages
    may render. On SQLite, ephemeral/cloud filesystems can hold an
    uninitialized database; on PostgreSQL it checks information_schema.
    Never writes and never runs DDL.
    """
    conn = get_connection()
    try:
        cursor = conn.cursor()
        if _db_backend() == "postgres":
            return _table_exists(cursor, "students")
        n = cursor.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name IN ('students','academic_programs','courses')"
        ).fetchone()[0]
        return n >= 3
    finally:
        conn.close()


def create_tables():
    """Run schema migrations every call; demo seeding runs once per DB path."""
    if _db_backend() == "postgres":
        # PostgreSQL schema is managed by database/migrations/pg_schema.sql;
        # SQLite DDL and demo seeding do not apply.
        _ensure_pg_schema()
        return
    from database.maintenance import MaintenanceModeError, maintenance_mode

    db_key = os.path.abspath(DB_PATH)
    conn = get_connection()
    cursor = conn.cursor()
    if maintenance_mode():
        # Read-only window: probe the actual schema instead of the
        # per-process _SCHEMA_READY_PATHS set (empty on a fresh process).
        # A migrated database needs no DDL, migrations or seeding — all of
        # which are writes the guard would block — so return early after
        # verifying core tables exist. An uninitialized database fails
        # before any DDL runs, leaving no partial schema behind.
        n = cursor.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name IN ('students','academic_programs','courses')"
        ).fetchone()[0]
        conn.close()
        if n < 3:
            raise MaintenanceModeError()
        _SCHEMA_READY_PATHS.add(db_key)
        return
    should_seed = db_key not in _SCHEMA_READY_PATHS

    # 1. Students table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            goal TEXT DEFAULT 'Master Artificial Intelligence',
            skill_level TEXT DEFAULT 'Beginner',
            streak_days INTEGER DEFAULT 3,
            xp_points INTEGER DEFAULT 150,
            avatar TEXT DEFAULT '🎓',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Migrate columns if students table existed without new columns
    columns = _table_column_names(cursor, "students")

    new_cols = [
        ("goal", "TEXT DEFAULT 'Master Artificial Intelligence'"),
        ("skill_level", "TEXT DEFAULT 'Beginner'"),
        ("streak_days", "INTEGER DEFAULT 3"),
        ("xp_points", "INTEGER DEFAULT 150"),
        ("avatar", "TEXT DEFAULT '🎓'"),
    ]
    for col_name, col_def in new_cols:
        if col_name not in columns:
            cursor.execute(f"ALTER TABLE students ADD COLUMN {col_name} {col_def}")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS auth_login_attempts (
            identifier TEXT PRIMARY KEY,
            failed_count INTEGER NOT NULL DEFAULT 0,
            locked_until REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0
        )
    """)

    # 2. Courses table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            slug TEXT UNIQUE NOT NULL,
            category TEXT NOT NULL,
            level TEXT NOT NULL,
            duration TEXT NOT NULL,
            description TEXT NOT NULL,
            modules_json TEXT NOT NULL,
            icon TEXT DEFAULT '📚'
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lesson_resources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            module_id INTEGER NOT NULL,
            learning_objectives TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL,
            video_title TEXT NOT NULL,
            video_url TEXT NOT NULL,
            video_provider TEXT NOT NULL,
            video_verified INTEGER NOT NULL DEFAULT 0,
            UNIQUE(course_id, module_id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)
    lesson_resource_columns = set(_table_column_names(cursor, "lesson_resources"))
    if "learning_objectives" not in lesson_resource_columns:
        cursor.execute(
            "ALTER TABLE lesson_resources ADD COLUMN learning_objectives TEXT NOT NULL DEFAULT ''"
        )
    if "video_verified" not in lesson_resource_columns:
        cursor.execute(
            "ALTER TABLE lesson_resources ADD COLUMN video_verified INTEGER NOT NULL DEFAULT 0"
        )

    # 3. Enrollments / Progress table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS enrollments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            progress_pct INTEGER DEFAULT 0,
            completed_modules TEXT DEFAULT '[]',
            enrolled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_accessed TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, course_id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)

    # 4. Assessments table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            topic TEXT NOT NULL,
            score INTEGER NOT NULL,
            total INTEGER NOT NULL,
            percentage REAL NOT NULL,
            weak_areas TEXT,
            feedback TEXT,
            taken_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    assessment_columns = set(_table_column_names(cursor, "assessments"))
    assessment_migrations = [
        ("level", "INTEGER NOT NULL DEFAULT 0"),
        ("question_ids", "TEXT NOT NULL DEFAULT '[]'"),
        ("questions_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("answers_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("xp_earned", "INTEGER NOT NULL DEFAULT 0"),
        ("mastery_status", "TEXT NOT NULL DEFAULT ''"),
        ("attempt_token", "TEXT"),
    ]
    for column_name, column_definition in assessment_migrations:
        if column_name not in assessment_columns:
            cursor.execute(
                f"ALTER TABLE assessments ADD COLUMN {column_name} {column_definition}"
            )
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_assessments_attempt_token
        ON assessments(attempt_token)
        WHERE attempt_token IS NOT NULL
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS quiz_progress (
            student_id INTEGER NOT NULL,
            topic TEXT NOT NULL,
            unlocked_level INTEGER NOT NULL DEFAULT 1,
            mastery_status TEXT NOT NULL DEFAULT '',
            seen_questions_json TEXT NOT NULL DEFAULT '{}',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (student_id, topic),
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # 5. AI Recommendations table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            priority TEXT NOT NULL,
            reason TEXT NOT NULL,
            action_link TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # 6. Chat History table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # 7. Parent Notes / Encouragement table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS parent_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            parent_name TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # 8. Parents / Guardians table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS parents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            parent_name TEXT NOT NULL,
            parent_email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            phone TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # 9. Teachers table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS teachers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            department TEXT DEFAULT 'AI & Machine Learning',
            avatar TEXT DEFAULT '👨‍🏫',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 10. Assignments table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            topic_id INTEGER,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            subject_course TEXT NOT NULL DEFAULT '',
            chapter_topic TEXT,
            starter_code TEXT DEFAULT '',
            problem_statement TEXT NOT NULL DEFAULT '',
            detailed_instructions TEXT,
            requirements TEXT,
            input_dataset TEXT,
            expected_output TEXT NOT NULL DEFAULT '',
            programming_language TEXT NOT NULL DEFAULT 'Python',
            max_marks INTEGER NOT NULL DEFAULT 100,
            max_xp INTEGER NOT NULL DEFAULT 100,
            teacher_name TEXT,
            due_date TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            late_submissions_enabled INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)

    # 11. Student Submissions table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            submission_text TEXT NOT NULL,
            submission_status TEXT DEFAULT 'Submitted',
            submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            submitted_at_timezone TEXT,
            is_late INTEGER DEFAULT 0,
            score_xp INTEGER DEFAULT 0,
            teacher_feedback TEXT DEFAULT '',
            graded_at TIMESTAMP,
            UNIQUE(assignment_id, student_id),
            FOREIGN KEY (assignment_id) REFERENCES assignments(id),
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # 12. Student Badges / Gamification table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS student_badges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            badge_key TEXT NOT NULL,
            badge_name TEXT NOT NULL,
            badge_icon TEXT NOT NULL,
            badge_desc TEXT NOT NULL,
            earned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, badge_key),
            FOREIGN KEY (student_id) REFERENCES students(id)
        )
    """)

    # 13. Course Completion Certificates table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS certificates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            certificate_code TEXT UNIQUE NOT NULL,
            issue_date TEXT NOT NULL,
            grade_honors TEXT NOT NULL,
            verification_hash TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, course_id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)

    # 13b. Separate teacher approval required before certificate issuance.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS certificate_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            exam_submission_id INTEGER NOT NULL,
            approved_by_teacher_id INTEGER NOT NULL,
            approval_note TEXT NOT NULL DEFAULT '',
            approved_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, course_id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (course_id) REFERENCES courses(id),
            FOREIGN KEY (exam_submission_id) REFERENCES exam_submissions(id),
            FOREIGN KEY (approved_by_teacher_id) REFERENCES teachers(id)
        )
    """)

    # NOTE: admin_certificate_approvals is intentionally NOT created here.
    # It is an explicit, additive migration (see
    # create_admin_certificate_approvals_schema() and
    # database/migrations/20261226_admin_certificate_approvals.sql) so
    # application startup never changes the live database schema.

    # 14. Student Notifications table (additive — no existing tables altered)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            notification_type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            related_assignment_id INTEGER,
            related_question_paper_id INTEGER,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (related_assignment_id) REFERENCES assignments(id),
            FOREIGN KEY (related_question_paper_id) REFERENCES question_papers(id)
        )
    """)
    # Additive column for grading dedupe (older DBs lack it)
    _notif_cols = _table_column_names(cursor, "notifications")
    if "related_submission_id" not in _notif_cols:
        cursor.execute(
            "ALTER TABLE notifications ADD COLUMN related_submission_id INTEGER")

    # 15. Teacher Notifications table (additive — isolated from student notifications)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS teacher_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            notification_type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            related_assignment_id INTEGER,
            related_submission_id INTEGER,
            related_paper_id INTEGER,
            related_paper_submission_id INTEGER,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (related_assignment_id) REFERENCES assignments(id),
            FOREIGN KEY (related_submission_id) REFERENCES submissions(id),
            FOREIGN KEY (related_paper_id) REFERENCES question_papers(id),
            FOREIGN KEY (related_paper_submission_id) REFERENCES paper_submissions(id)
        )
    """)

    # 16. Parent Notifications table (additive — one row per linked guardian)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS parent_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parent_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            notification_type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            related_assignment_id INTEGER,
            related_question_paper_id INTEGER,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (parent_id) REFERENCES parents(id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (related_assignment_id) REFERENCES assignments(id),
            FOREIGN KEY (related_question_paper_id) REFERENCES question_papers(id)
        )
    """)

    # 17. Admin Activity Notifications table (additive — platform-wide feed)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS admin_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notification_type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            actor_type TEXT NOT NULL DEFAULT '',
            actor_name TEXT NOT NULL DEFAULT '',
            related_student_id INTEGER,
            related_teacher_id INTEGER,
            related_parent_id INTEGER,
            related_assignment_id INTEGER,
            related_question_paper_id INTEGER,
            related_submission_id INTEGER,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 17b. Email delivery observability log (additive)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS email_delivery_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipient TEXT NOT NULL,
            subject TEXT NOT NULL DEFAULT '',
            email_kind TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 1,
            detail TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    migrate_academic_schema(conn)
    conn.commit()

    if should_seed:
        # Ensure all courses are populated and dummy student data seeded
        seed_default_courses(cursor)
        seed_lesson_resources(cursor)
        seed_demo_student(cursor)
        seed_dummy_student_data(cursor)
        seed_default_parent(cursor)
        seed_default_teacher_and_assignments(cursor)
        seed_default_badges(cursor)
        seed_default_certificates(cursor)
    conn.commit()

    conn.close()
    _SCHEMA_READY_PATHS.add(db_key)


def seed_demo_student(cursor):
    if not DEMO_STUDENT_EMAIL or not DEMO_STUDENT_PASSWORD:
        return

    cursor.execute("SELECT id FROM students WHERE LOWER(email) = ?", (DEMO_STUDENT_EMAIL,))
    if cursor.fetchone():
        return

    cursor.execute("""
        INSERT INTO students (name, email, password, goal, skill_level)
        VALUES (?, ?, ?, ?, ?)
    """, (
        "Demo Student",
        DEMO_STUDENT_EMAIL,
        hash_password(DEMO_STUDENT_PASSWORD),
        "AI Engineer & LLM Specialist",
        "Intermediate",
    ))


def seed_default_courses(cursor):
    sample_courses = [
        (
            "Foundations of Python for AI",
            "python-for-ai",
            "Programming",
            "Beginner",
            "4 Weeks • 12 Lessons",
            "Master modern Python syntax, object-oriented concepts, NumPy, Pandas, and data vectorization essential for artificial intelligence engineering.",
            json.dumps([
                {"id": 1, "title": "Modern Python Setup & Virtual Environments", "duration": "25 min", "completed": False},
                {"id": 2, "title": "Advanced Data Structures & Comprehensions", "duration": "40 min", "completed": False},
                {"id": 3, "title": "NumPy Arrays, Matrix Math & Vectorization", "duration": "45 min", "completed": False},
                {"id": 4, "title": "Pandas DataFrames, Cleaning & Feature Prep", "duration": "50 min", "completed": False},
                {"id": 5, "title": "Object-Oriented Programming for AI Pipelines", "duration": "35 min", "completed": False},
            ]),
            "🐍"
        ),
        (
            "Machine Learning Algorithms & Optimization",
            "machine-learning-core",
            "Machine Learning",
            "Intermediate",
            "6 Weeks • 18 Lessons",
            "In-depth intuition and implementation of Linear Regression, Logistic Classifiers, Decision Trees, Ensembles (Random Forests, XGBoost), and gradient optimization.",
            json.dumps([
                {"id": 1, "title": "Loss Functions & Gradient Descent Mathematics", "duration": "45 min", "completed": False},
                {"id": 2, "title": "Supervised Learning: Regressors & Classifiers", "duration": "50 min", "completed": False},
                {"id": 3, "title": "Decision Trees, Boosting & XGBoost Mastery", "duration": "60 min", "completed": False},
                {"id": 4, "title": "Unsupervised Clustering & Dimensionality Reduction (PCA)", "duration": "40 min", "completed": False},
                {"id": 5, "title": "Model Evaluation, ROC-AUC & Cross-Validation", "duration": "35 min", "completed": False},
            ]),
            "⚡"
        ),
        (
            "Deep Learning & Neural Network Architectures",
            "deep-learning-architectures",
            "Deep Learning",
            "Advanced",
            "8 Weeks • 24 Lessons",
            "Build and train multi-layer perceptrons, Convolutional Networks (CNNs), Recurrent Networks (LSTMs), and Transformer attention mechanisms from scratch.",
            json.dumps([
                {"id": 1, "title": "Perceptrons & PyTorch Tensor Fundamentals", "duration": "40 min", "completed": False},
                {"id": 2, "title": "Backpropagation & Computational Graphs", "duration": "55 min", "completed": False},
                {"id": 3, "title": "Convolutional Networks for Vision & Feature Extraction", "duration": "60 min", "completed": False},
                {"id": 4, "title": "Self-Attention Mechanism & Transformer Encoder", "duration": "65 min", "completed": False},
                {"id": 5, "title": "Model Regularization, Dropout & Learning Rate Schedulers", "duration": "45 min", "completed": False},
            ]),
            "🧠"
        ),
        (
            "Generative AI & Large Language Models (LLMs)",
            "generative-ai-llms",
            "Generative AI",
            "Intermediate",
            "5 Weeks • 15 Lessons",
            "Explore prompt engineering, fine-tuning, Retrieval-Augmented Generation (RAG) pipelines, vector databases, and autonomous AI agents.",
            json.dumps([
                {"id": 1, "title": "Prompt Engineering Techniques (CoT, ReAct)", "duration": "30 min", "completed": False},
                {"id": 2, "title": "Embeddings & Vector Databases (Chroma/FAISS)", "duration": "45 min", "completed": False},
                {"id": 3, "title": "Building RAG Applications with LangChain", "duration": "60 min", "completed": False},
                {"id": 4, "title": "Fine-Tuning Open Source LLMs with LoRA/QLoRA", "duration": "70 min", "completed": False},
                {"id": 5, "title": "Multi-Agent Workflows & Tool Calling", "duration": "50 min", "completed": False},
            ]),
            "✨"
        ),
        (
            "Computer Vision & Deep Visual Recognition",
            "computer-vision-pytorch",
            "Deep Learning",
            "Advanced",
            "6 Weeks • 18 Lessons",
            "Implement image classification, object detection (YOLOv8), segmentation (Mask R-CNN), and generative diffusion models.",
            json.dumps([
                {"id": 1, "title": "Image Representations, Tensors & Color Spaces", "duration": "35 min", "completed": False},
                {"id": 2, "title": "Convolution Operations, Pooling & ResNet Blocks", "duration": "50 min", "completed": False},
                {"id": 3, "title": "Real-Time Object Detection with YOLOv8", "duration": "60 min", "completed": False},
                {"id": 4, "title": "Semantic & Instance Segmentation Architectures", "duration": "55 min", "completed": False},
                {"id": 5, "title": "Latent Diffusion & Image Generation Mechanics", "duration": "65 min", "completed": False},
            ]),
            "👁️"
        ),
        (
            "Production MLOps & Model Deployment",
            "mlops-production-pipelines",
            "Engineering",
            "Intermediate",
            "4 Weeks • 14 Lessons",
            "Package, containerize, monitor, and deploy production machine learning models with FastAPI, Docker, MLflow, and cloud inference.",
            json.dumps([
                {"id": 1, "title": "Building High-Throughput Inference APIs with FastAPI", "duration": "40 min", "completed": False},
                {"id": 2, "title": "Containerizing ML Pipelines with Docker & Compose", "duration": "45 min", "completed": False},
                {"id": 3, "title": "Experiment Tracking & Registry with MLflow", "duration": "50 min", "completed": False},
                {"id": 4, "title": "Model Quantization & ONNX Runtime Optimization", "duration": "40 min", "completed": False},
                {"id": 5, "title": "Data Drift Detection & Live Performance Monitoring", "duration": "45 min", "completed": False},
            ]),
            "🛠️"
        )
    ]

    for c in sample_courses:
        cursor.execute("""
            INSERT OR IGNORE INTO courses (title, slug, category, level, duration, description, modules_json, icon)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, c)


def seed_lesson_resources(cursor):
    cursor.execute("SELECT id, slug, modules_json FROM courses")
    courses = cursor.fetchall()
    for course_id, course_slug, modules_json in courses:
        course_resources = LESSON_CONTENT.get(course_slug, {})
        for module in json.loads(modules_json):
            resource = course_resources.get(module["id"])
            if not resource:
                continue
            cursor.execute("""
                INSERT INTO lesson_resources (
                    course_id, module_id, learning_objectives, notes,
                    video_title, video_url, video_provider, video_verified
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(course_id, module_id) DO UPDATE SET
                    learning_objectives = excluded.learning_objectives,
                    notes = excluded.notes,
                    video_title = excluded.video_title,
                    video_url = excluded.video_url,
                    video_provider = excluded.video_provider,
                    video_verified = excluded.video_verified
            """, (
                course_id,
                module["id"],
                resource["objectives"],
                resource["notes"],
                resource["video_title"],
                resource["video_url"],
                resource["video_provider"],
                int(resource["video_verified"]),
            ))


def seed_dummy_student_data(cursor):
    """Populates realistic dummy data for demo student."""
    if not DEMO_STUDENT_EMAIL:
        return
    cursor.execute("SELECT id FROM students WHERE LOWER(email) = ?", (DEMO_STUDENT_EMAIL,))
    row = cursor.fetchone()
    if not row:
        return
    student_id = row[0]

    cursor.execute(
        "SELECT COUNT(*) FROM assessments WHERE student_id = ?",
        (student_id,),
    )
    has_quiz_history = cursor.fetchone()[0] > 0

    cursor.execute("""
        UPDATE students
        SET goal = 'AI Engineer & LLM Specialist',
            skill_level = 'Intermediate',
            streak_days = 5,
            xp_points = CASE WHEN ? THEN xp_points ELSE 580 END,
            avatar = '🎓'
        WHERE id = ?
    """, (int(has_quiz_history), student_id))

    # Enroll in courses with realistic progress
    cursor.execute("SELECT id, slug FROM courses")
    courses = cursor.fetchall()

    for c_id, slug in courses:
        if "python" in slug:
            cursor.execute("""
                INSERT OR REPLACE INTO enrollments (student_id, course_id, progress_pct, completed_modules, last_accessed)
                VALUES (?, ?, 100, '[1, 2, 3, 4]', CURRENT_TIMESTAMP)
            """, (student_id, c_id))
        elif "machine-learning" in slug:
            cursor.execute("""
                INSERT OR REPLACE INTO enrollments (student_id, course_id, progress_pct, completed_modules, last_accessed)
                VALUES (?, ?, 40, '[1, 2]', CURRENT_TIMESTAMP)
            """, (student_id, c_id))
        elif "deep-learning" in slug:
            cursor.execute("""
                INSERT OR REPLACE INTO enrollments (student_id, course_id, progress_pct, completed_modules, last_accessed)
                VALUES (?, ?, 20, '[1]', CURRENT_TIMESTAMP)
            """, (student_id, c_id))
        elif "generative" in slug:
            cursor.execute("""
                INSERT OR REPLACE INTO enrollments (student_id, course_id, progress_pct, completed_modules, last_accessed)
                VALUES (?, ?, 20, '[1]', CURRENT_TIMESTAMP)
            """, (student_id, c_id))

    # Seed assessments if none exist
    cursor.execute("SELECT COUNT(*) FROM assessments WHERE student_id = ?", (student_id,))
    if cursor.fetchone()[0] == 0:
        cursor.executemany("""
            INSERT INTO assessments (student_id, topic, score, total, percentage, weak_areas, feedback, taken_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            (student_id, "Python for AI & Data", 3, 3, 100.0, "None! Complete Mastery", "Outstanding score! You have proven complete command over Python vectorization, NumPy C-buffers, and Pandas manipulation.", "2026-10-01 14:22:10"),
            (student_id, "Machine Learning Foundations", 2, 3, 66.7, "Regularization & Variance", "Good performance. Review L1/L2 penalty mechanics and bias-variance tradeoff to achieve complete mastery.", "2026-10-02 16:45:30"),
            (student_id, "Deep Learning & LLMs", 3, 3, 100.0, "None! Complete Mastery", "Exceptional intuition regarding Transformer positional encodings and RAG architectures.", "2026-10-03 09:12:45")
        ])

    # Seed recommendations if none exist
    cursor.execute("SELECT COUNT(*) FROM recommendations WHERE student_id = ?", (student_id,))
    if cursor.fetchone()[0] == 0:
        cursor.executemany("""
            INSERT INTO recommendations (student_id, title, category, priority, reason, action_link, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [
            (student_id, "Targeted Practice: L2 Regularization & Shrinkage Penalties", "Machine Learning", "High", "Based on your ML assessment score (66.7%), practice tuning lambda penalty coefficients to reduce overfitting in high-dimensional datasets.", "Courses", "2026-10-02 16:46:00"),
            (student_id, "Hands-On Project: End-to-End RAG Application with LangChain", "Generative AI", "Medium", "Since you scored 100% on the Deep Learning & LLMs assessment, apply your knowledge to construct a document retrieval agent using ChromaDB.", "Courses", "2026-10-03 09:13:00"),
            (student_id, "Advance: Multi-GPU Distributed Training with PyTorch DDP", "Deep Learning", "Medium", "Accelerate your deep learning pipelines by understanding distributed data parallelism and gradient synchronization.", "Courses", "2026-10-03 10:00:00")
        ])


def seed_default_parent(cursor):
    """Seeds a configured demo parent account linked to the demo student."""
    if not all((DEMO_STUDENT_EMAIL, DEMO_PARENT_EMAIL, DEMO_PARENT_PASSWORD)):
        return
    cursor.execute("SELECT id FROM students WHERE LOWER(email) = ?", (DEMO_STUDENT_EMAIL,))
    row = cursor.fetchone()
    if not row:
        return
    student_id = row[0]
    cursor.execute("SELECT id FROM parents WHERE LOWER(parent_email) = ?", (DEMO_PARENT_EMAIL,))
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO parents (student_id, parent_name, parent_email, password, phone)
            VALUES (?, ?, ?, ?, ?)
        """, (
            student_id,
            "Demo Parent",
            DEMO_PARENT_EMAIL,
            hash_password(DEMO_PARENT_PASSWORD),
            "",
        ))


def seed_default_teacher_and_assignments(cursor):
    """Seeds a configured demo teacher account and curriculum assignments."""
    if not DEMO_TEACHER_EMAIL or not DEMO_TEACHER_PASSWORD:
        return
    cursor.execute("SELECT id FROM teachers WHERE LOWER(email) = ?", (DEMO_TEACHER_EMAIL,))
    t_row = cursor.fetchone()
    if not t_row:
        cursor.execute("""
            INSERT INTO teachers (name, email, password, department, avatar)
            VALUES (?, ?, ?, ?, ?)
        """, (
            "Demo Teacher",
            DEMO_TEACHER_EMAIL,
            hash_password(DEMO_TEACHER_PASSWORD),
            "AI & Machine Learning",
            "👨‍🏫",
        ))
        teacher_id = cursor.lastrowid
    else:
        teacher_id = t_row[0]

    # Check assignments
    cursor.execute("SELECT COUNT(*) FROM assignments WHERE teacher_id = ?", (teacher_id,))
    if cursor.fetchone()[0] == 0:
        cursor.execute("SELECT id FROM courses WHERE slug = 'python-for-ai'")
        c1 = cursor.fetchone()
        c1_id = c1[0] if c1 else 1

        cursor.execute("SELECT id FROM courses WHERE slug = 'machine-learning-fundamentals'")
        c2 = cursor.fetchone()
        c2_id = c2[0] if c2 else 2

        cursor.execute("SELECT id FROM courses WHERE slug = 'deep-learning-architectures'")
        c3 = cursor.fetchone()
        c3_id = c3[0] if c3 else 3

        cursor.executemany("""
            INSERT INTO assignments (teacher_id, course_id, title, description, subject_course, problem_statement, expected_output, starter_code, due_date, max_xp, teacher_name, programming_language, max_marks)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            (teacher_id, c1_id, "NumPy Pairwise Distance Vectorization",
             "Implement a vectorized Euclidean distance computation between two sets of feature vectors without Python for loops.",
             "Foundations of Python for AI",
             "Implement a vectorized Euclidean distance computation between two sets of feature vectors without Python for loops. Return a distance matrix of shape (len(X), len(Y)).",
             "A 2-D NumPy array of shape (len(X), len(Y)) containing pairwise Euclidean distances.",
             "import numpy as np\n\ndef pairwise_distances(X, Y):\n    # Return distance matrix of shape (len(X), len(Y))\n    diff = X[:, np.newaxis, :] - Y[np.newaxis, :, :]\n    return np.sqrt(np.sum(diff ** 2, axis=-1))",
             "2026-10-15", 100, "Demo Teacher", "Python", 100),
            (teacher_id, c2_id, "Regularized Logistic Regression with L2 Penalty",
             "Construct a logistic regression model with L2 penalty and gradient descent updates across 100 epochs.",
             "Machine Learning Fundamentals",
             "Construct a logistic regression model with L2 penalty and gradient descent updates across 100 epochs.",
             "A trained model returning class probabilities for the supplied feature matrix.",
             "import numpy as np\n\ndef sigmoid(z):\n    return 1 / (1 + np.exp(-z))\n\ndef train_logistic_l2(X, y, lr=0.01, lambda_reg=0.1):\n    pass",
             "2026-10-20", 120, "Demo Teacher", "Python", 100),
            (teacher_id, c3_id, "PyTorch Multi-Head Self-Attention Implementation",
             "Build a custom PyTorch nn.Module for scaled dot-product multi-head attention.",
             "Deep Learning & LLMs",
             "Build a custom PyTorch nn.Module for scaled dot-product multi-head attention.",
             "A working nn.Module that returns attention-weighted outputs for a batch of sequences.",
             "import torch\nimport torch.nn as nn\n\nclass CustomMultiHeadAttention(nn.Module):\n    def __init__(self, d_model=128, num_heads=4):\n        super().__init__()\n        # Initialize linear projections\n        pass",
             "2026-10-25", 150, "Demo Teacher", "Python", 100)
        ])

        # Seed 1 completed submission for the configured demo student
        cursor.execute("SELECT id FROM students WHERE LOWER(email) = ?", (DEMO_STUDENT_EMAIL,))
        s_row = cursor.fetchone()
        if s_row:
            s_id = s_row[0]
            cursor.execute("SELECT id FROM assignments LIMIT 1")
            a_row = cursor.fetchone()
            if a_row:
                a_id = a_row[0]
                cursor.execute("""
                    INSERT OR IGNORE INTO submissions (assignment_id, student_id, submission_text, submission_status, score_xp, teacher_feedback, submitted_at, graded_at)
                    VALUES (?, ?, ?, 'Graded', 100, ?, '2026-10-02 18:30:00', '2026-10-03 08:45:00')
                """, (a_id, s_id,
                      "Vectorized pairwise distance matrix implemented with NumPy broadcasting. Benchmark demonstrated 92x speedup compared to nested loops.",
                      "Brilliant vectorization! Flawless use of broadcasting and axes reduction. Full 100 XP awarded."))


def seed_default_badges(cursor):
    """Seeds default gamification badges for the configured demo student."""
    if not DEMO_STUDENT_EMAIL:
        return
    cursor.execute("SELECT id FROM students WHERE LOWER(email) = ?", (DEMO_STUDENT_EMAIL,))
    s_row = cursor.fetchone()
    if not s_row:
        return
    student_id = s_row[0]

    badges_data = [
        (student_id, "first_step", "First Steps", "🚀", "Enrolled in your first advanced AI curriculum track", "2026-10-01 10:00:00"),
        (student_id, "streak_5", "5-Day Streak Master", "🔥", "Maintained 5 consecutive days of continuous active study", "2026-10-03 08:00:00"),
        (student_id, "python_pro", "Python AI Virtuoso", "🐍", "Scored 100% on the Python for AI Diagnostic Assessment", "2026-10-01 14:25:00"),
        (student_id, "deep_diver", "Neural Pioneer", "🧠", "Scored 100% on Deep Learning & LLMs Diagnostic Quiz", "2026-10-03 09:15:00"),
        (student_id, "code_runner", "Terminal Pilot", "⚡", "Executed code in the interactive Python sandbox", "2026-10-02 11:30:00"),
        (student_id, "assignment_star", "Top Submitter", "📝", "Completed and earned full marks on Teacher Assignment", "2026-10-03 08:45:00")
    ]
    cursor.executemany("""
        INSERT OR IGNORE INTO student_badges (student_id, badge_key, badge_name, badge_icon, badge_desc, earned_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, badges_data)


def seed_default_certificates(cursor):
    """Seeds a default certificate for the configured demo student."""
    if not DEMO_STUDENT_EMAIL:
        return
    cursor.execute("SELECT id FROM students WHERE LOWER(email) = ?", (DEMO_STUDENT_EMAIL,))
    s_row = cursor.fetchone()
    if not s_row:
        return
    student_id = s_row[0]

    cursor.execute("SELECT id, title FROM courses WHERE slug = 'python-for-ai'")
    c_row = cursor.fetchone()
    if not c_row:
        return
    course_id = c_row[0]

    cursor.execute("SELECT COUNT(*) FROM certificates WHERE student_id = ? AND course_id = ?", (student_id, course_id))
    if cursor.fetchone()[0] == 0:
        cert_code = "LAI-2026-PYAI-8842"
        raw_sig = f"LearnAI:{student_id}:{course_id}:{cert_code}:Verified"
        v_hash = hashlib.sha256(raw_sig.encode()).hexdigest()[:16].upper()
        cursor.execute("""
            INSERT OR IGNORE INTO certificates (student_id, course_id, certificate_code, issue_date, grade_honors, verification_hash)
            VALUES (?, ?, ?, '2026-10-02', 'High Honors Distinction (100% Mastery)', ?)
        """, (student_id, course_id, cert_code, v_hash))


# -------------------------------------------------------------
# STUDENT AUTH & MANAGEMENT
# -------------------------------------------------------------

def register_student(
    name: str,
    email: str,
    password: str | None = None,
    goal: str = "Master Artificial Intelligence",
    skill_level: str = "Beginner",
    learner_category: str | None = None,
    program_code: str | None = None,
    academic_year: str | None = None,
    semester_or_year: str | None = None,
    password_hash: str | None = None,
) -> int:
    """Create a student and optional academic profile without defaulting old accounts."""
    if password_hash is None and not password:
        raise ValueError("A password or password hash is required.")
    create_tables()
    academic_details = None
    if learner_category:
        academic_details = _normalize_student_academic_details(
            learner_category, program_code, academic_year, semester_or_year
        )
    conn = get_connection()
    cursor = conn.cursor()
    try:
        conn.execute("BEGIN IMMEDIATE")
        hashed = password_hash if password_hash else hash_password(password)
        cursor.execute("""
            INSERT INTO students (name, email, password, goal, skill_level, streak_days, xp_points)
            VALUES (?, ?, ?, ?, ?, 1, 100)
        """, (name.strip(), email.strip().lower(), hashed, goal, skill_level))
        student_id = cursor.lastrowid
        if academic_details:
            cursor.execute("""
                INSERT INTO student_academic_profiles (
                    student_id, learner_category, program_code, academic_year, semester_or_year
                ) VALUES (?, ?, ?, ?, ?)
            """, (student_id, *academic_details))
        cursor.execute("""
            SELECT c.id
            FROM courses c
            WHERE c.is_active = 1 AND c.publication_status = 'published'
              AND (
                  c.course_type IN ('legacy', 'skill')
                  OR (
                      c.course_type = 'academic'
                      AND c.program_code = ?
                      AND c.program_code NOT IN ('BSc', 'BA')
                  )
              )
            ORDER BY c.id LIMIT 1
        """, (
            academic_details[1] if academic_details else None,
        ))
        first_course = cursor.fetchone()
        if first_course:
            cursor.execute("""
                INSERT OR IGNORE INTO enrollments (
                    student_id, course_id, progress_pct, completed_modules
                ) VALUES (?, ?, 0, '[]')
            """, (student_id, first_course[0]))
        _insert_admin_notification(
            cursor, "student_registered",
            f"New student registered: {name.strip()}",
            f"{name.strip()} ({email.strip().lower()}) joined LearnAI.",
            actor_type="student", actor_name=name.strip(),
            related_student_id=student_id)
        conn.commit()
        return student_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def login_student(email: str, password: str):
    """Authenticates student. Supports both hashed and legacy plaintext passwords."""
    create_tables()
    email_clean = email.strip().lower()
    if is_login_locked(email_clean):
        return None
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, name, email, password, goal, skill_level, streak_days, xp_points, avatar
        FROM students WHERE email = ?
    """, (email_clean,))

    row = cursor.fetchone()
    conn.close()

    if not row:
        record_failed_login(email_clean)
        return None

    stored_pass = row[3]
    if verify_password(password, stored_pass):
        _upgrade_legacy_password_hash("students", row[0], password, stored_pass)
        clear_failed_logins(email_clean)
        return {
            "id": row[0],
            "name": row[1],
            "email": row[2],
            "goal": row[4] or "Master Artificial Intelligence",
            "skill_level": row[5] or "Beginner",
            "streak_days": row[6] or 1,
            "xp_points": row[7] or 100,
            "avatar": row[8] or "🎓"
        }
    record_failed_login(email_clean)
    return None


def get_student_by_id(student_id: int):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, name, email, goal, skill_level, streak_days, xp_points, avatar
        FROM students WHERE id = ?
    """, (student_id,))
    row = cursor.fetchone()
    conn.close()
    if row:
        return {
            "id": row[0],
            "name": row[1],
            "email": row[2],
            "goal": row[3] or "Master Artificial Intelligence",
            "skill_level": row[4] or "Beginner",
            "streak_days": row[5] or 1,
            "xp_points": row[6] or 100,
            "avatar": row[7] or "🎓"
        }
    return None


def get_academic_programs():
    """Return active academic programs in their configured order."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT code, name
        FROM academic_programs
        WHERE is_active = 1
        ORDER BY CASE code
            WHEN 'MCA' THEN 1 WHEN 'MBA' THEN 2 WHEN 'BCA' THEN 3
            WHEN 'BBA' THEN 4 WHEN 'BCom' THEN 5 WHEN 'BA' THEN 6
            WHEN 'BSc' THEN 7 ELSE 8
        END, name
    """)
    rows = cursor.fetchall()
    conn.close()
    return [{"code": row[0], "name": row[1]} for row in rows]


def _normalize_program_code(program_code: str | None) -> str | None:
    clean_program = (program_code or "").strip()
    if not clean_program:
        return None
    programs_by_casefold = {program.casefold(): program for program in ACADEMIC_PROGRAMS}
    program = programs_by_casefold.get(clean_program.casefold())
    if not program:
        raise ValueError("Select one of the supported academic programs.")
    return program


def _normalize_student_academic_details(
    learner_category: str,
    program_code: str | None,
    academic_year: str | None,
    semester_or_year: str | None,
):
    category = (learner_category or "").strip().lower()
    if category not in LEARNER_CATEGORIES:
        raise ValueError("Select a supported learner category.")

    program = _normalize_program_code(program_code)

    year = (academic_year or "").strip() or None
    period = (semester_or_year or "").strip() or None
    if category == "external_learner":
        if program or year or period:
            raise ValueError("External learners cannot be assigned academic degree details.")
    elif category == "current_college_student" and not all((program, year, period)):
        raise ValueError(
            "Current college students must provide a program, academic year, and semester/year."
        )
    elif bool(program) != bool(year) or bool(program) != bool(period):
        raise ValueError(
            "Provide the program, academic year, and semester/year together, or leave all three blank."
        )

    return category, program, year, period


def get_student_academic_profile(student_id: int):
    """Return optional academic details; legacy accounts without a row return None."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT learner_category, program_code, academic_year, semester_or_year
        FROM student_academic_profiles
        WHERE student_id = ?
    """, (student_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "learner_category": row[0],
        "program_code": row[1],
        "academic_year": row[2],
        "semester_or_year": row[3],
    }


def update_student_academic_profile(
    student_id: int,
    learner_category: str,
    program_code: str | None = None,
    academic_year: str | None = None,
    semester_or_year: str | None = None,
):
    """Create or update academic details without changing student authentication data."""
    category, program, year, period = _normalize_student_academic_details(
        learner_category, program_code, academic_year, semester_or_year
    )
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM students WHERE id = ?", (student_id,))
        if not cursor.fetchone():
            raise ValueError("The student account does not exist.")
        cursor.execute("""
            INSERT INTO student_academic_profiles (
                student_id, learner_category, program_code, academic_year, semester_or_year
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(student_id) DO UPDATE SET
                learner_category = excluded.learner_category,
                program_code = excluded.program_code,
                academic_year = excluded.academic_year,
                semester_or_year = excluded.semester_or_year,
                updated_at = CURRENT_TIMESTAMP
        """, (student_id, category, program, year, period))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_teacher_program_permissions(teacher_id: int):
    """List programs assigned to a teacher by the trusted administrator workflow."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT program_code
        FROM teacher_program_permissions
        WHERE teacher_id = ?
        ORDER BY program_code
    """, (teacher_id,))
    rows = cursor.fetchall()
    conn.close()
    return [row[0] for row in rows]


def _admin_configuration() -> tuple[str, str]:
    return (
        get_config_value("LEARNAI_ADMIN_EMAIL").strip().casefold(),
        get_config_value("LEARNAI_ADMIN_PASSWORD_HASH").strip(),
    )


def hash_admin_password(password: str, salt: str | None = None) -> str:
    """Create the PBKDF2 hash used for the single environment-configured admin."""
    if not password:
        raise ValueError("An administrator password is required.")
    salt_value = salt or secrets.token_hex(16)
    if not re.fullmatch(r"[0-9a-fA-F]{32,128}", salt_value):
        raise ValueError("The administrator password salt is invalid.")
    iterations = 600_000
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_value), iterations
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt_value.lower()}${digest}"


def _verify_admin_password(password: str, password_hash: str) -> bool:
    try:
        algorithm, raw_iterations, salt, expected = password_hash.split("$", 3)
        iterations = int(raw_iterations)
        if (
            algorithm != "pbkdf2_sha256"
            or not 100_000 <= iterations <= 2_000_000
            or not re.fullmatch(r"[0-9a-fA-F]{32,128}", salt)
            or not re.fullmatch(r"[0-9a-fA-F]{64}", expected)
        ):
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations
        ).hex()
        return hmac.compare_digest(actual, expected.lower())
    except (AttributeError, TypeError, ValueError):
        return False


def authenticate_admin(email: str, password: str) -> dict | None:
    """Authenticate the one configured admin and issue a signed, expiring session."""
    configured_email, password_hash = _admin_configuration()
    if not isinstance(email, str) or not isinstance(password, str):
        return None
    clean_email = (email or "").strip().casefold()
    password_valid = _verify_admin_password(password, password_hash)
    if not (
        configured_email
        and password_hash
        and clean_email
        and hmac.compare_digest(
            clean_email.encode("utf-8"), configured_email.encode("utf-8")
        )
        and password_valid
    ):
        return None

    issued_at = int(datetime.now().timestamp())
    expires_at = issued_at + ADMIN_SESSION_SECONDS
    nonce = secrets.token_urlsafe(24)
    message = f"{clean_email}\0{issued_at}\0{expires_at}\0{nonce}"
    signature = hmac.new(
        password_hash.encode("utf-8"), message.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return {
        "email": clean_email,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "nonce": nonce,
        "signature": signature,
    }


def is_admin_session_valid(admin_session: object) -> bool:
    """Verify an admin session signature, configured identity, and expiration."""
    if not isinstance(admin_session, dict):
        return False
    configured_email, password_hash = _admin_configuration()
    try:
        email = admin_session["email"]
        issued_at = admin_session["issued_at"]
        expires_at = admin_session["expires_at"]
        nonce = admin_session["nonce"]
        signature = admin_session["signature"]
        if (
            not configured_email
            or not password_hash
            or not isinstance(email, str)
            or not hmac.compare_digest(
                email.encode("utf-8"), configured_email.encode("utf-8")
            )
            or type(issued_at) is not int
            or type(expires_at) is not int
            or not isinstance(nonce, str)
            or not isinstance(signature, str)
        ):
            return False
        now = int(datetime.now().timestamp())
        if not issued_at <= now < expires_at:
            return False
        if expires_at - issued_at != ADMIN_SESSION_SECONDS:
            return False
        message = f"{email}\0{issued_at}\0{expires_at}\0{nonce}"
        expected = hmac.new(
            password_hash.encode("utf-8"), message.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(signature, expected)
    except (KeyError, TypeError, ValueError):
        return False


def _require_admin_session(admin_session: object) -> None:
    if not is_admin_session_valid(admin_session):
        raise PermissionError("A valid administrator session is required.")


def logout_admin(session_state: dict) -> None:
    """Clear server-side Streamlit state for the administrator session."""
    session_state.pop("admin_session", None)
    session_state.pop("admin_last_activity", None)


def set_teacher_program_permissions(
    admin_session: dict,
    teacher_id: int,
    program_codes: list[str],
) -> None:
    """Replace academic-program permissions after validating the admin session."""
    _require_admin_session(admin_session)
    if not isinstance(program_codes, list):
        raise ValueError("Program permissions must be supplied as a list.")
    normalized = []
    for code in program_codes:
        program = str(code).strip()
        if program not in ACADEMIC_PROGRAMS:
            raise ValueError("Select only supported academic programs.")
        if program not in normalized:
            normalized.append(program)

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM teachers WHERE id = ?", (teacher_id,))
        if not cursor.fetchone():
            raise ValueError("The teacher account does not exist.")
        cursor.execute(
            "DELETE FROM teacher_program_permissions WHERE teacher_id = ?",
            (teacher_id,),
        )
        cursor.executemany(
            "INSERT INTO teacher_program_permissions (teacher_id, program_code) "
            "VALUES (?, ?)",
            [(teacher_id, program) for program in normalized],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_teacher_accounts():
    """Return non-sensitive teacher details for the administrator panel."""
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT id, name, email, department, profession, specialization,
                   experience_years, created_at
            FROM teachers ORDER BY name COLLATE NOCASE, id
        """).fetchall()
    finally:
        conn.close()
    return [{
        "id": row[0],
        "name": row[1],
        "email": row[2],
        "department": row[3],
        "profession": row[4],
        "specialization": row[5],
        "experience_years": row[6],
        "created_at": row[7],
    } for row in rows]


def get_admin_dashboard(admin_session: dict) -> dict:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        counts = conn.execute("""
            SELECT
                (SELECT COUNT(*) FROM students),
                (SELECT COUNT(*) FROM teachers),
                (SELECT COUNT(*) FROM courses),
                (SELECT COUNT(*) FROM assignments)
        """).fetchone()
        cursor = conn.cursor()
        computed = [pct for _, _, pct in _iter_enrollment_progress(cursor)]
        overall = round(sum(computed) / len(computed), 1) if computed else 0
        return {
            "students": counts[0],
            "teachers": counts[1],
            "courses": counts[2],
            "assignments": counts[3],
            "overall_progress_pct": overall,
        }
    finally:
        conn.close()


def get_admin_teachers(admin_session: dict) -> list[dict]:
    _require_admin_session(admin_session)
    teachers = get_teacher_accounts()
    conn = get_connection()
    try:
        for teacher in teachers:
            teacher["program_permissions"] = [
                row[0] for row in conn.execute(
                    "SELECT program_code FROM teacher_program_permissions "
                    "WHERE teacher_id = ? ORDER BY program_code",
                    (teacher["id"],),
                )
            ]
            teacher["course_permissions"] = [
                row[0] for row in conn.execute(
                    "SELECT course_id FROM teacher_course_permissions "
                    "WHERE teacher_id = ? ORDER BY course_id",
                    (teacher["id"],),
                )
            ]
        return teachers
    finally:
        conn.close()


def get_admin_students(admin_session: dict) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT s.id, s.name, s.email, s.goal, s.skill_level, s.streak_days,
                   s.xp_points, s.created_at, p.learner_category, p.program_code,
                   p.academic_year, p.semester_or_year,
                   COUNT(DISTINCT e.course_id)
            FROM students s
            LEFT JOIN student_academic_profiles p ON p.student_id = s.id
            LEFT JOIN enrollments e ON e.student_id = s.id
            GROUP BY s.id, p.student_id
            ORDER BY s.name COLLATE NOCASE, s.id
        """).fetchall()
        progress_by_student = {}
        for student_id, _, pct in _iter_enrollment_progress(conn.cursor()):
            progress_by_student.setdefault(student_id, []).append(pct)
        return [{
            "id": row[0], "name": row[1], "email": row[2],
            "goal": row[3], "skill_level": row[4], "streak_days": row[5],
            "xp_points": row[6], "created_at": row[7],
            "learner_category": row[8], "program_code": row[9],
            "academic_year": row[10], "semester_or_year": row[11],
            "enrollment_count": row[12],
            "average_progress_pct": (
                round(sum(progress_by_student[row[0]]) / len(progress_by_student[row[0]]), 1)
                if progress_by_student.get(row[0]) else 0
            ),
        } for row in rows]
    finally:
        conn.close()


def update_admin_teacher_profile(
    admin_session: dict,
    teacher_id: int,
    name: str,
    email: str,
    department: str = "",
    profession: str = "",
    specialization: str = "",
    experience_years: int | None = None,
) -> None:
    _require_admin_session(admin_session)
    clean_name = (name or "").strip()
    clean_email = (email or "").strip().lower()
    if not clean_name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean_email):
        raise ValueError("Enter a valid teacher name and email address.")
    if experience_years is not None and (
        type(experience_years) is not int or experience_years < 0
    ):
        raise ValueError("Experience must be a non-negative whole number.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE teachers
            SET name = ?, email = ?, department = ?, profession = ?,
                specialization = ?, experience_years = ?
            WHERE id = ?
        """, (
            clean_name, clean_email, (department or "").strip(),
            (profession or "").strip(), (specialization or "").strip(),
            experience_years, teacher_id,
        ))
        if cursor.rowcount != 1:
            raise ValueError("The teacher account does not exist.")
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise ValueError("That email address is already in use.") from error
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_admin_student_profile(
    admin_session: dict,
    student_id: int,
    name: str,
    goal: str,
    skill_level: str,
) -> None:
    _require_admin_session(admin_session)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("The student name is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE students SET name = ?, goal = ?, skill_level = ?
            WHERE id = ?
        """, (clean_name, (goal or "").strip(), (skill_level or "").strip(), student_id))
        if cursor.rowcount != 1:
            raise ValueError("The student account does not exist.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_admin_student_academic_profile(
    admin_session: dict,
    student_id: int,
    learner_category: str,
    program_code: str | None = None,
    academic_year: str | None = None,
    semester_or_year: str | None = None,
) -> None:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        if not conn.execute("SELECT 1 FROM students WHERE id = ?", (student_id,)).fetchone():
            raise ValueError("The student account does not exist.")
    finally:
        conn.close()
    update_student_academic_profile(
        student_id, learner_category, program_code, academic_year, semester_or_year
    )


def get_admin_courses(admin_session: dict) -> list[dict]:
    _require_admin_session(admin_session)
    return get_all_courses()


def get_admin_assignments(admin_session: dict) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT a.id, a.title, a.teacher_id, t.name, a.course_id, c.title,
                   a.due_date, a.max_xp, a.created_at, COUNT(s.id)
            FROM assignments a
            LEFT JOIN teachers t ON t.id = a.teacher_id
            LEFT JOIN courses c ON c.id = a.course_id
            LEFT JOIN submissions s ON s.assignment_id = a.id
            GROUP BY a.id, t.id, c.id
            ORDER BY a.created_at DESC, a.id DESC
        """).fetchall()
        return [{
            "id": row[0], "title": row[1], "teacher_id": row[2],
            "teacher_name": row[3], "course_id": row[4],
            "course_title": row[5], "due_date": row[6], "max_xp": row[7],
            "created_at": row[8], "submission_count": row[9],
        } for row in rows]
    finally:
        conn.close()


def get_admin_enrollments(
    admin_session: dict, course_id: int | None = None
) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        query = """
            SELECT e.id, e.student_id, s.name, s.email, e.course_id, c.title,
                   e.progress_pct, e.completed_modules, e.enrolled_at, e.last_accessed,
                   c.modules_json
            FROM enrollments e
            JOIN students s ON s.id = e.student_id
            JOIN courses c ON c.id = e.course_id
        """
        params: tuple = ()
        if course_id is not None:
            query += " WHERE e.course_id = ?"
            params = (course_id,)
        query += " ORDER BY c.title COLLATE NOCASE, s.name COLLATE NOCASE"
        cursor = conn.cursor()
        rows = cursor.execute(query, params).fetchall()
        return [{
            "enrollment_id": row[0], "student_id": row[1],
            "student_name": row[2], "student_email": row[3],
            "course_id": row[4], "course_title": row[5],
            "progress_pct": _calculate_course_progress(
                cursor,
                row[1],
                row[4],
                json.loads(row[10] or "[]"),
                _read_module_progress(row[7])[0],
            ),
            "completed_modules": _read_module_progress(row[7])[0],
            "enrolled_at": row[8], "last_accessed": row[9],
        } for row in rows]
    finally:
        conn.close()


def _require_admin_course(cursor, admin_session: dict, course_id: int):
    _require_admin_session(admin_session)
    cursor.execute(
        "SELECT id, course_type FROM courses WHERE id = ?",
        (course_id,),
    )
    course = cursor.fetchone()
    if not course:
        raise ValueError("The course does not exist.")
    return course


def get_admin_course_outline(admin_session: dict, course_id: int) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _require_admin_course(cursor, admin_session, course_id)
        chapters = cursor.execute("""
            SELECT id, title, description, learning_objectives, position, is_active
            FROM course_chapters WHERE course_id = ? ORDER BY position, id
        """, (course_id,)).fetchall()
        outline = []
        for chapter in chapters:
            topics = cursor.execute("""
                SELECT id, title, description, learning_objectives, notes,
                       important_concepts, position, is_active
                FROM course_topics WHERE chapter_id = ? ORDER BY position, id
            """, (chapter[0],)).fetchall()
            topic_records = []
            for topic in topics:
                resources = cursor.execute("""
                    SELECT id, resource_type, title, url, original_filename, mime_type,
                           content
                    FROM topic_resources WHERE topic_id = ? ORDER BY id
                """, (topic[0],)).fetchall()
                quiz = cursor.execute("""
                    SELECT id, title, passing_pct, time_limit_minutes, is_active
                    FROM topic_quizzes WHERE topic_id = ?
                """, (topic[0],)).fetchone()
                quiz_record = None
                if quiz:
                    questions = cursor.execute("""
                        SELECT id, prompt, options_json, correct_answer, explanation,
                               marks, position
                        FROM topic_quiz_questions
                        WHERE quiz_id = ? ORDER BY position, id
                    """, (quiz[0],)).fetchall()
                    quiz_record = {
                        "id": quiz[0], "title": quiz[1], "passing_pct": quiz[2],
                        "time_limit_minutes": quiz[3], "is_active": bool(quiz[4]),
                        "attempt_count": cursor.execute(
                            "SELECT COUNT(*) FROM topic_quiz_attempts WHERE quiz_id = ?",
                            (quiz[0],),
                        ).fetchone()[0],
                        "questions": [{
                            "id": row[0], "prompt": row[1],
                            "options": json.loads(row[2]),
                            "correct_answer": row[3], "explanation": row[4],
                            "marks": row[5],
                        } for row in questions],
                    }
                topic_records.append({
                    "id": topic[0], "title": topic[1], "description": topic[2],
                    "learning_objectives": topic[3], "notes": topic[4],
                    "important_concepts": topic[5], "position": topic[6],
                    "is_active": bool(topic[7]),
                    "resources": [{
                        "id": row[0], "type": row[1], "title": row[2],
                        "url": row[3], "filename": row[4], "mime_type": row[5],
                        "content_text": (
                            (row[6].decode("utf-8", errors="replace")
                             if isinstance(row[6], (bytes, bytearray)) else row[6])
                            if row[1] == "reading" and row[6] else ""
                        ),
                    } for row in resources],
                    "quiz": quiz_record,
                })
            outline.append({
                "id": chapter[0], "title": chapter[1], "description": chapter[2],
                "learning_objectives": chapter[3], "position": chapter[4],
                "is_active": bool(chapter[5]), "topics": topic_records,
            })
        return outline
    finally:
        conn.close()


def get_admin_legacy_lesson_resources(
    admin_session: dict, course_id: int
) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        cursor = conn.cursor()
        course = _require_admin_course(cursor, admin_session, course_id)
        if course[1] != "legacy":
            raise ValueError("This operation is only available for legacy courses.")
        modules = cursor.execute(
            "SELECT modules_json FROM courses WHERE id = ?",
            (course_id,),
        ).fetchone()
        module_ids = [
            item["id"] for item in json.loads(modules[0] or "[]")
        ]
        resources = cursor.execute("""
            SELECT module_id, learning_objectives, notes, video_title, video_url,
                   video_provider, video_verified
            FROM lesson_resources WHERE course_id = ? ORDER BY module_id
        """, (course_id,)).fetchall()
        by_module = {row[0]: row for row in resources}
        return [{
            "module_id": module_id,
            "learning_objectives": by_module[module_id][1] if module_id in by_module else "",
            "notes": by_module[module_id][2] if module_id in by_module else "",
            "video_title": by_module[module_id][3] if module_id in by_module else "",
            "video_url": by_module[module_id][4] if module_id in by_module else "",
            "video_provider": by_module[module_id][5] if module_id in by_module else "",
            "video_verified": bool(by_module[module_id][6]) if module_id in by_module else False,
            "exists": module_id in by_module,
        } for module_id in module_ids]
    finally:
        conn.close()


def update_admin_legacy_lesson_resource(
    admin_session: dict,
    course_id: int,
    module_id: int,
    learning_objectives: str,
    notes: str,
    video_title: str,
    video_url: str,
    video_provider: str,
    video_verified: bool,
) -> None:
    _require_admin_session(admin_session)
    if type(video_verified) is not bool:
        raise ValueError("Video verification status must be a boolean.")
    clean_notes = (notes or "").strip()
    clean_title = (video_title or "").strip()
    clean_url = (video_url or "").strip()
    clean_provider = (video_provider or "").strip()
    if not clean_notes or not clean_title or not clean_provider:
        raise ValueError("Lesson notes, video title, and provider are required.")
    if not clean_url.startswith("https://"):
        raise ValueError("Lesson video links must use HTTPS.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        course = _require_admin_course(cursor, admin_session, course_id)
        if course[1] != "legacy":
            raise ValueError("This operation is only available for legacy courses.")
        modules = cursor.execute(
            "SELECT modules_json FROM courses WHERE id = ?",
            (course_id,),
        ).fetchone()
        module_ids = {
            item["id"] for item in json.loads(modules[0] or "[]")
        }
        if type(module_id) is not int or module_id not in module_ids:
            raise ValueError("The lesson module does not exist in this course.")
        cursor.execute("""
            INSERT INTO lesson_resources (
                course_id, module_id, learning_objectives, notes,
                video_title, video_url, video_provider, video_verified
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(course_id, module_id) DO UPDATE SET
                learning_objectives = excluded.learning_objectives,
                notes = excluded.notes,
                video_title = excluded.video_title,
                video_url = excluded.video_url,
                video_provider = excluded.video_provider,
                video_verified = excluded.video_verified
        """, (
            course_id, module_id, (learning_objectives or "").strip(),
            clean_notes, clean_title, clean_url, clean_provider,
            int(video_verified),
        ))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_admin_course_chapter(
    admin_session: dict,
    course_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
) -> int:
    _require_admin_session(admin_session)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Chapter title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _require_admin_course(cursor, admin_session, course_id)
        position = cursor.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM course_chapters WHERE course_id = ?",
            (course_id,),
        ).fetchone()[0]
        cursor.execute("""
            INSERT INTO course_chapters (
                course_id, title, description, learning_objectives, position
            ) VALUES (?, ?, ?, ?, ?)
        """, (
            course_id, clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), position,
        ))
        chapter_id = cursor.lastrowid
        conn.commit()
        return chapter_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_admin_course_chapter(
    admin_session: dict,
    chapter_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
) -> None:
    _require_admin_session(admin_session)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Chapter title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT course_id FROM course_chapters WHERE id = ?",
            (chapter_id,),
        ).fetchone()
        if not row:
            raise ValueError("The chapter does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        cursor.execute("""
            UPDATE course_chapters
            SET title = ?, description = ?, learning_objectives = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), chapter_id,
        ))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def archive_admin_course_chapter(admin_session: dict, chapter_id: int) -> None:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT course_id FROM course_chapters WHERE id = ?",
            (chapter_id,),
        ).fetchone()
        if not row:
            raise ValueError("The chapter does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        cursor.execute(
            "UPDATE course_chapters SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (chapter_id,),
        )
        cursor.execute(
            "UPDATE course_topics SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE chapter_id = ?",
            (chapter_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_admin_course_chapter_active(
    admin_session: dict, chapter_id: int, is_active: bool
) -> None:
    _require_admin_session(admin_session)
    if type(is_active) is not bool:
        raise ValueError("Chapter active status must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT course_id FROM course_chapters WHERE id = ?",
            (chapter_id,),
        ).fetchone()
        if not row:
            raise ValueError("The chapter does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        cursor.execute("""
            UPDATE course_chapters
            SET is_active = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (int(is_active), chapter_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_admin_course_topic(
    admin_session: dict,
    chapter_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
    notes: str = "",
    important_concepts: str = "",
) -> int:
    _require_admin_session(admin_session)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Topic title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT course_id FROM course_chapters WHERE id = ? AND is_active = 1",
            (chapter_id,),
        ).fetchone()
        if not row:
            raise ValueError("The chapter is unavailable.")
        _require_admin_course(cursor, admin_session, row[0])
        position = cursor.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM course_topics WHERE chapter_id = ?",
            (chapter_id,),
        ).fetchone()[0]
        cursor.execute("""
            INSERT INTO course_topics (
                chapter_id, title, description, learning_objectives, notes,
                important_concepts, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            chapter_id, clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), (notes or "").strip(),
            (important_concepts or "").strip(), position,
        ))
        topic_id = cursor.lastrowid
        conn.commit()
        return topic_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_admin_course_topic(
    admin_session: dict,
    topic_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
    notes: str = "",
    important_concepts: str = "",
) -> None:
    _require_admin_session(admin_session)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Topic title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT ch.course_id FROM course_topics topic
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            WHERE topic.id = ?
        """, (topic_id,)).fetchone()
        if not row:
            raise ValueError("The topic does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        cursor.execute("""
            UPDATE course_topics
            SET title = ?, description = ?, learning_objectives = ?, notes = ?,
                important_concepts = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), (notes or "").strip(),
            (important_concepts or "").strip(), topic_id,
        ))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def archive_admin_course_topic(admin_session: dict, topic_id: int) -> None:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT ch.course_id FROM course_topics topic
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            WHERE topic.id = ?
        """, (topic_id,)).fetchone()
        if not row:
            raise ValueError("The topic does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        cursor.execute(
            "UPDATE course_topics SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (topic_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_admin_course_topic_active(
    admin_session: dict, topic_id: int, is_active: bool
) -> None:
    _require_admin_session(admin_session)
    if type(is_active) is not bool:
        raise ValueError("Topic active status must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT ch.course_id, ch.is_active FROM course_topics topic
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            WHERE topic.id = ?
        """, (topic_id,)).fetchone()
        if not row:
            raise ValueError("The topic does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        if is_active and not row[1]:
            raise ValueError("Restore the parent chapter before restoring this topic.")
        cursor.execute("""
            UPDATE course_topics
            SET is_active = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (int(is_active), topic_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_admin_topic_resource(
    admin_session: dict,
    topic_id: int,
    resource_type: str,
    title: str,
    url: str | None = None,
    original_filename: str | None = None,
    mime_type: str | None = None,
    content: bytes | None = None,
    category: str | None = None,
) -> int:
    _require_admin_session(admin_session)
    resource_type = (resource_type or "").strip().lower()
    clean_title = (title or "").strip()
    clean_url = (url or "").strip() or None
    filename = (original_filename or "").strip() or None
    clean_mime = (mime_type or "").strip().lower() or None
    valid_categories = {"notes", "videos", "examples", "exercises"}
    clean_category = (category or "").strip().lower()
    if clean_category and clean_category not in valid_categories:
        raise ValueError("Category must be one of: Notes, Videos, Examples, Exercises.")
    if resource_type not in {"link", "video", "document", "reading"} or not clean_title:
        raise ValueError("Choose a supported resource type and enter its title.")
    if resource_type in {"link", "video"}:
        if not clean_url or not clean_url.startswith("https://") or content:
            raise ValueError("Learning links must use HTTPS and cannot include file data.")
    elif content and resource_type == "document":
        if len(content) > 10 * 1024 * 1024:
            raise ValueError("Uploaded resources must be 10 MB or smaller.")
        if not filename or clean_mime not in {"application/pdf", "text/plain"}:
            raise ValueError("Upload a PDF or plain-text learning document.")
        clean_url = None
    elif content and resource_type == "reading":
        if len(content) > 1024 * 1024:
            raise ValueError("Reading material must be 1 MB or smaller.")
        clean_mime = "text/plain"
        clean_url = None
    else:
        raise ValueError("Document resources need an uploaded file.")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT ch.course_id FROM course_topics topic
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            WHERE topic.id = ?
        """, (topic_id,)).fetchone()
        if not row:
            raise ValueError("The topic does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        try:
            cursor.execute("""
                INSERT INTO topic_resources (
                    topic_id, resource_type, title, url, original_filename, mime_type, content, category
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (topic_id, resource_type, clean_title, clean_url, filename, clean_mime, content, clean_category or None))
        except sqlite3.OperationalError:
            cursor.execute("""
                INSERT INTO topic_resources (
                    topic_id, resource_type, title, url, original_filename, mime_type, content
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (topic_id, resource_type, clean_title, clean_url, filename, clean_mime, content))
        resource_id = cursor.lastrowid
        conn.commit()
        return resource_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_admin_topic_resource(admin_session: dict, resource_id: int) -> None:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT topic_id, ch.course_id
            FROM topic_resources resource
            JOIN course_topics topic ON topic.id = resource.topic_id
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            WHERE resource.id = ?
        """, (resource_id,)).fetchone()
        if not row:
            raise ValueError("The learning resource does not exist.")
        _require_admin_course(cursor, admin_session, row[1])
        cursor.execute("DELETE FROM topic_resources WHERE id = ?", (resource_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_admin_topic_resource(
    admin_session: dict,
    resource_id: int,
    title: str,
    url: str | None = None,
    original_filename: str | None = None,
    mime_type: str | None = None,
    content: bytes | None = None,
    category: str | None = None,
) -> None:
    _require_admin_session(admin_session)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Resource title is required.")
    clean_url = (url or "").strip() or None
    valid_categories = {"notes", "videos", "examples", "exercises"}
    clean_category = (category or "").strip().lower()
    if clean_category and clean_category not in valid_categories:
        raise ValueError("Category must be one of: Notes, Videos, Examples, Exercises.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        try:
            row = cursor.execute("""
                SELECT resource.topic_id, resource.resource_type, ch.course_id,
                       resource.original_filename, resource.mime_type, resource.content,
                       resource.category
                FROM topic_resources resource
                JOIN course_topics topic ON topic.id = resource.topic_id
                JOIN course_chapters ch ON ch.id = topic.chapter_id
                WHERE resource.id = ?
            """, (resource_id,)).fetchone()
        except sqlite3.OperationalError:
            row = cursor.execute("""
                SELECT resource.topic_id, resource.resource_type, ch.course_id,
                       resource.original_filename, resource.mime_type, resource.content,
                       NULL AS category
                FROM topic_resources resource
                JOIN course_topics topic ON topic.id = resource.topic_id
                JOIN course_chapters ch ON ch.id = topic.chapter_id
                WHERE resource.id = ?
            """, (resource_id,)).fetchone()
        if not row:
            raise ValueError("The learning resource does not exist.")
        _require_admin_course(cursor, admin_session, row[2])
        if row[1] in {"link", "video"} and (
            not clean_url or not clean_url.startswith("https://")
        ):
            raise ValueError("Learning links must use HTTPS.")
        if row[1] not in {"link", "video"}:
            clean_url = None
        filename = (original_filename or "").strip() or row[3]
        clean_mime = (mime_type or "").strip().lower() or row[4]
        stored_content = content if content is not None else row[5]
        if content is not None and row[1] == "document":
            if len(content) > 10 * 1024 * 1024:
                raise ValueError("Uploaded resources must be 10 MB or smaller.")
            if not filename or clean_mime not in {"application/pdf", "text/plain"}:
                raise ValueError("Upload a PDF or plain-text learning document.")
        elif content is not None and row[1] == "reading":
            if len(content) > 1024 * 1024:
                raise ValueError("Reading material must be 1 MB or smaller.")
            clean_mime = "text/plain"
        elif content is not None:
            raise ValueError("Link resources cannot include file data.")
        final_category = clean_category or row[6]
        try:
            cursor.execute("""
                UPDATE topic_resources
                SET title = ?, url = ?, original_filename = ?, mime_type = ?, content = ?,
                    category = ?
                WHERE id = ?
            """, (clean_title, clean_url, filename, clean_mime, stored_content,
                  final_category or None, resource_id))
        except sqlite3.OperationalError:
            cursor.execute("""
                UPDATE topic_resources
                SET title = ?, url = ?, original_filename = ?, mime_type = ?, content = ?
                WHERE id = ?
            """, (clean_title, clean_url, filename, clean_mime, stored_content, resource_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_admin_topic_quiz(
    admin_session: dict,
    topic_id: int,
    title: str,
    questions: list[dict],
    passing_pct: int = 70,
    time_limit_minutes: int | None = None,
) -> int:
    _require_admin_session(admin_session)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Quiz title is required.")
    _validate_percentage(passing_pct, "quiz passing")
    if time_limit_minutes is not None and (
        type(time_limit_minutes) is not int or time_limit_minutes < 1
    ):
        raise ValueError("Time limit must be a positive number of minutes.")
    if not isinstance(questions, list) or not questions:
        raise ValueError("Add at least one quiz question.")
    normalized = []
    for question in questions:
        if not isinstance(question, dict):
            raise ValueError("Each quiz question must be a JSON object.")
        prompt = str(question.get("prompt", "")).strip()
        options = question.get("options")
        if isinstance(options, dict):
            options = [
                {"id": str(key), "text": str(value).strip()}
                for key, value in options.items()
            ]
        if not isinstance(options, list) or len(options) < 2:
            raise ValueError("Each question needs at least two answer options.")
        clean_options = []
        option_ids = set()
        for option in options:
            if not isinstance(option, dict):
                raise ValueError("Quiz options must contain IDs and text.")
            option_id = str(option.get("id", "")).strip()
            option_text = str(option.get("text", "")).strip()
            if not option_id or not option_text or option_id in option_ids:
                raise ValueError("Quiz options require unique IDs and non-empty text.")
            option_ids.add(option_id)
            clean_options.append({"id": option_id, "text": option_text})
        correct = str(question.get("correct_answer", "")).strip()
        marks = question.get("marks", 1)
        if not prompt or correct not in option_ids or type(marks) is not int or marks < 1:
            raise ValueError("Each quiz question needs a prompt, valid answer, and positive marks.")
        normalized.append((
            prompt, json.dumps(clean_options, ensure_ascii=False), correct,
            str(question.get("explanation", "")).strip(), marks,
        ))

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT ch.course_id FROM course_topics topic
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            WHERE topic.id = ?
        """, (topic_id,)).fetchone()
        if not row:
            raise ValueError("The topic does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        quiz = cursor.execute(
            "SELECT id FROM topic_quizzes WHERE topic_id = ?",
            (topic_id,),
        ).fetchone()
        if quiz:
            attempt_count = cursor.execute(
                "SELECT COUNT(*) FROM topic_quiz_attempts WHERE quiz_id = ?",
                (quiz[0],),
            ).fetchone()[0]
            if attempt_count:
                existing_questions = cursor.execute("""
                    SELECT prompt, options_json, correct_answer, explanation, marks
                    FROM topic_quiz_questions
                    WHERE quiz_id = ? ORDER BY position, id
                """, (quiz[0],)).fetchall()
                if normalized != [tuple(row) for row in existing_questions]:
                    raise ValueError(
                        "This quiz has student attempts; its questions cannot be replaced. "
                        "You may update quiz metadata or deactivate the quiz."
                    )
                cursor.execute("""
                    UPDATE topic_quizzes SET title = ?, passing_pct = ?,
                        time_limit_minutes = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (clean_title, passing_pct, time_limit_minutes, quiz[0]))
                conn.commit()
                return quiz[0]
            quiz_id = quiz[0]
            cursor.execute("""
                UPDATE topic_quizzes SET title = ?, passing_pct = ?,
                    time_limit_minutes = ?, is_active = 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (clean_title, passing_pct, time_limit_minutes, quiz_id))
            cursor.execute(
                "DELETE FROM topic_quiz_questions WHERE quiz_id = ?",
                (quiz_id,),
            )
        else:
            cursor.execute("""
                INSERT INTO topic_quizzes (topic_id, title, passing_pct, time_limit_minutes)
                VALUES (?, ?, ?, ?)
            """, (topic_id, clean_title, passing_pct, time_limit_minutes))
            quiz_id = cursor.lastrowid
        cursor.executemany("""
            INSERT INTO topic_quiz_questions (
                quiz_id, prompt, options_json, correct_answer, explanation, marks, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [
            (quiz_id, *question, position)
            for position, question in enumerate(normalized)
        ])
        conn.commit()
        return quiz_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_admin_topic_quiz_active(
    admin_session: dict, topic_id: int, is_active: bool
) -> None:
    _require_admin_session(admin_session)
    if type(is_active) is not bool:
        raise ValueError("Quiz active status must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT ch.course_id FROM course_topics topic
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            WHERE topic.id = ?
        """, (topic_id,)).fetchone()
        if not row:
            raise ValueError("The topic does not exist.")
        _require_admin_course(cursor, admin_session, row[0])
        cursor.execute(
            "UPDATE topic_quizzes SET is_active = ?, updated_at = CURRENT_TIMESTAMP WHERE topic_id = ?",
            (int(is_active), topic_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _clean_library_topic_title(title: object, course_title: str) -> str:
    clean = re.sub(r"\s+", " ", str(title or "")).strip().rstrip(".")
    course_clean = re.sub(r"\s+", " ", str(course_title or "")).strip()
    if course_clean and clean.casefold().startswith(course_clean.casefold()):
        clean = clean[len(course_clean):].strip(" :-–—")
    if not clean:
        clean = str(title or "").strip()
    lowered = clean.casefold()
    if lowered.endswith(" concepts"):
        return "Core concepts"
    if lowered.endswith(" practice"):
        return "Guided practice"
    if lowered == "review checkpoint":
        return "Review checkpoint"
    return clean[:1].upper() + clean[1:] if clean else clean


def _outline_from_course_modules(modules_json: str, course_title: str) -> list[dict]:
    try:
        modules = json.loads(modules_json or "[]")
    except (TypeError, json.JSONDecodeError) as error:
        raise ValueError("Course module outline is invalid.") from error
    if not isinstance(modules, list) or not modules:
        raise ValueError("Course has no module outline to populate.")
    chapters = []
    for module in modules:
        if not isinstance(module, dict):
            raise ValueError("Each module must be a structured object.")
        chapter_title = str(module.get("title", "")).strip()
        raw_topics = module.get("topics")
        if not chapter_title or not isinstance(raw_topics, list) or not raw_topics:
            raise ValueError("Each module needs a title and at least one topic.")
        topics = []
        for raw_topic in raw_topics:
            if isinstance(raw_topic, dict):
                topic = dict(raw_topic)
                topic["title"] = _clean_library_topic_title(
                    raw_topic.get("title", ""), course_title
                )
            else:
                topic = {
                    "title": _clean_library_topic_title(raw_topic, course_title),
                    "description": _clean_library_topic_title(raw_topic, course_title),
                }
            if not str(topic.get("title", "")).strip():
                raise ValueError("Each module topic needs a title.")
            topics.append(topic)
        chapters.append({
            "title": chapter_title,
            "description": chapter_title,
            "topics": topics,
        })
    return chapters


def _population_outline_chapters(outline: object) -> list[dict]:
    if isinstance(outline, dict):
        chapters = outline.get("chapters")
    else:
        chapters = outline
    if not isinstance(chapters, list) or not chapters:
        raise ValueError("Content outline must contain at least one chapter.")
    return chapters


def _insert_population_topic_extras(cursor, topic_id: int, topic: dict, topic_title: str) -> tuple[int, bool]:
    resource_count = 0
    quiz_created = False
    materials = topic.get("learning_materials", [])
    if not isinstance(materials, list):
        raise ValueError("Topic learning materials must be a list.")
    for material in materials:
        material_title = str(
            material.get("title", "") if isinstance(material, dict) else material
        ).strip()
        material_content = str(
            material.get("content", "") if isinstance(material, dict) else material
        ).strip()
        if material_title and material_content:
            cursor.execute("""
                INSERT INTO topic_resources (
                    topic_id, resource_type, title, mime_type, content
                ) VALUES (?, 'reading', ?, 'text/plain', ?)
            """, (topic_id, material_title, material_content.encode("utf-8")))
            resource_count += 1
    suggestions = topic.get("youtube_search_suggestions", [])
    if not isinstance(suggestions, list):
        raise ValueError("Video search suggestions must be a list.")
    for suggestion in suggestions:
        query = str(suggestion).strip()
        if query:
            cursor.execute("""
                INSERT INTO topic_resources (
                    topic_id, resource_type, title, mime_type, content
                ) VALUES (?, 'reading', ?, 'text/plain', ?)
            """, (
                topic_id, f"YouTube search suggestion: {query}",
                f"Search YouTube for: {query}".encode("utf-8"),
            ))
            resource_count += 1
    extra_resources = topic.get("resources", [])
    if not isinstance(extra_resources, list):
        raise ValueError("Topic resources must be a list.")
    for resource in extra_resources:
        if not isinstance(resource, dict):
            raise ValueError("Each topic resource must be a structured object.")
        resource_type = str(
            resource.get("type") or resource.get("resource_type") or ""
        ).strip().lower()
        resource_title = str(resource.get("title", "")).strip()
        if resource_type not in {"link", "video", "reading"} or not resource_title:
            raise ValueError(
                "Bulk topic resources must be link, video, or reading with a title."
            )
        if resource_type in {"link", "video"}:
            url = str(resource.get("url", "")).strip()
            if (
                not url.startswith("https://")
                or resource.get("content")
                or resource.get("content_text")
            ):
                raise ValueError("Learning links must use HTTPS and cannot include text content.")
            cursor.execute("""
                INSERT INTO topic_resources (
                    topic_id, resource_type, title, url, mime_type
                ) VALUES (?, ?, ?, ?, NULL)
            """, (topic_id, resource_type, resource_title, url))
        else:
            content_value = resource.get("content_text", resource.get("content", ""))
            if isinstance(content_value, bytes):
                content_bytes = content_value
            else:
                content_bytes = str(content_value).encode("utf-8")
            if not content_bytes:
                raise ValueError("Reading resources need text content.")
            if len(content_bytes) > 1024 * 1024:
                raise ValueError("Reading material must be 1 MB or smaller.")
            cursor.execute("""
                INSERT INTO topic_resources (
                    topic_id, resource_type, title, mime_type, content
                ) VALUES (?, 'reading', ?, 'text/plain', ?)
            """, (topic_id, resource_title, content_bytes))
        resource_count += 1
    questions = topic.get("quiz_questions", [])
    if questions:
        if not isinstance(questions, list) or not questions:
            raise ValueError("Topic quiz questions must be a non-empty list.")
        normalized_questions = []
        for question in questions:
            if not isinstance(question, dict):
                raise ValueError("Each quiz question must be a structured object.")
            prompt = str(question.get("prompt", "")).strip()
            options = question.get("options")
            if isinstance(options, dict):
                options = [
                    {"id": str(key), "text": str(value).strip()}
                    for key, value in options.items()
                ]
            if not isinstance(options, list) or len(options) < 2:
                raise ValueError("Each quiz question needs at least two options.")
            clean_options = []
            option_ids = set()
            for option in options:
                if not isinstance(option, dict):
                    raise ValueError("Quiz options must include IDs and text.")
                option_id = str(option.get("id", "")).strip()
                option_text = str(option.get("text", "")).strip()
                if not option_id or not option_text or option_id in option_ids:
                    raise ValueError("Generated quiz options are invalid.")
                option_ids.add(option_id)
                clean_options.append({"id": option_id, "text": option_text})
            correct = str(question.get("correct_answer", "")).strip()
            marks = question.get("marks", 1)
            if (
                not prompt or correct not in option_ids
                or type(marks) is not int or marks < 1
            ):
                raise ValueError("Generated quiz question has an invalid answer or score.")
            normalized_questions.append((
                prompt, json.dumps(clean_options, ensure_ascii=False), correct,
                str(question.get("explanation", "")).strip(), marks,
            ))
        passing_pct = _validate_percentage(
            topic.get("quiz_passing_pct", 70), "quiz passing"
        )
        time_limit = topic.get("quiz_time_limit_minutes")
        if time_limit is not None and (
            type(time_limit) is not int or time_limit < 1
        ):
            raise ValueError("Time limit must be a positive number of minutes.")
        quiz_title = str(topic.get("quiz_title", "")).strip() or f"{topic_title} Quiz"
        cursor.execute("""
            INSERT INTO topic_quizzes (topic_id, title, passing_pct, time_limit_minutes)
            VALUES (?, ?, ?, ?)
        """, (topic_id, quiz_title, passing_pct, time_limit))
        quiz_id = cursor.lastrowid
        cursor.executemany("""
            INSERT INTO topic_quiz_questions (
                quiz_id, prompt, options_json, correct_answer,
                explanation, marks, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [
            (quiz_id, *question, position)
            for position, question in enumerate(normalized_questions)
        ])
        quiz_created = True
    return resource_count, quiz_created


def populate_admin_course_content(
    admin_session: dict,
    course_id: int,
    outline: object = None,
    clear_modules_json: bool = True,
) -> dict:
    """Populate a draft academic course outline atomically as an administrator."""
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        course = cursor.execute("""
            SELECT title, learning_objectives, modules_json, course_type,
                   publication_status, is_active
            FROM courses WHERE id = ?
        """, (course_id,)).fetchone()
        if not course:
            raise ValueError("The course does not exist.")
        if course[3] != "academic":
            raise ValueError("Structured population is available only for academic courses.")
        if course[4] != "draft" or course[5]:
            raise ValueError("Only inactive draft academic courses can be populated.")
        for table_name in (
            "enrollments", "certificates", "course_chapters", "lesson_resources"
        ):
            if cursor.execute(
                f"SELECT 1 FROM {table_name} WHERE course_id = ? LIMIT 1",
                (course_id,),
            ).fetchone():
                raise ValueError(
                    "This course already has learning history or content; "
                    "use admin content management instead of bulk population."
                )
        if outline is None:
            chapters = _outline_from_course_modules(course[2], course[0])
        else:
            chapters = _population_outline_chapters(outline)
        topic_total = 0
        resource_total = 0
        quiz_total = 0
        for chapter_position, chapter in enumerate(chapters):
            if not isinstance(chapter, dict):
                raise ValueError("Each chapter must be a structured object.")
            chapter_title = str(chapter.get("title", "")).strip()
            topics = chapter.get("topics")
            if not chapter_title or not isinstance(topics, list) or not topics:
                raise ValueError("Each chapter needs a title and at least one topic.")
            cursor.execute("""
                INSERT INTO course_chapters (
                    course_id, title, description, learning_objectives, position
                ) VALUES (?, ?, ?, ?, ?)
            """, (
                course_id, chapter_title,
                str(chapter.get("description", "")).strip(),
                str(chapter.get("learning_objectives", "")).strip(),
                chapter_position,
            ))
            chapter_id = cursor.lastrowid
            for topic_position, topic in enumerate(topics):
                if not isinstance(topic, dict):
                    raise ValueError("Each topic must be a structured object.")
                topic_title = str(topic.get("title", "")).strip()
                if not topic_title:
                    raise ValueError("Each topic needs a title.")
                cursor.execute("""
                    INSERT INTO course_topics (
                        chapter_id, title, description, learning_objectives, notes,
                        important_concepts, position
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    chapter_id, topic_title,
                    str(topic.get("description", "")).strip(),
                    str(topic.get("learning_objectives", "")).strip(),
                    str(topic.get("notes", "")).strip(),
                    str(topic.get("important_concepts", "")).strip(),
                    topic_position,
                ))
                topic_id = cursor.lastrowid
                added_resources, quiz_created = _insert_population_topic_extras(
                    cursor, topic_id, topic, topic_title
                )
                resource_total += added_resources
                quiz_total += int(quiz_created)
                topic_total += 1
        if clear_modules_json:
            cursor.execute(
                "UPDATE courses SET modules_json = '[]' WHERE id = ?",
                (course_id,),
            )
        conn.commit()
        return {
            "course_id": course_id,
            "chapters": len(chapters),
            "topics": topic_total,
            "resources": resource_total,
            "quizzes": quiz_total,
            "modules_json_cleared": bool(clear_modules_json),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_admin_assignment_submissions(
    admin_session: dict, assignment_id: int
) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT sub.id, sub.assignment_id, a.title, sub.student_id, s.name,
                   s.email, sub.submission_text, sub.submission_status, sub.score_xp,
                   sub.teacher_feedback, sub.submitted_at, sub.graded_at
            FROM submissions sub
            JOIN assignments a ON a.id = sub.assignment_id
            JOIN students s ON s.id = sub.student_id
            WHERE sub.assignment_id = ?
            ORDER BY sub.submitted_at DESC, sub.id DESC
        """, (assignment_id,)).fetchall()
        return [{
            "id": row[0], "assignment_id": row[1], "assignment_title": row[2],
            "student_id": row[3], "student_name": row[4], "student_email": row[5],
            "submission_text": row[6], "status": row[7], "score_xp": row[8],
            "teacher_feedback": row[9], "submitted_at": row[10], "graded_at": row[11],
        } for row in rows]
    finally:
        conn.close()


def get_admin_certificates(admin_session: dict) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT cert.id, cert.certificate_code, cert.issue_date, cert.grade_honors,
                   cert.student_id, student.name, cert.course_id, course.title
            FROM certificates cert
            JOIN students student ON student.id = cert.student_id
            JOIN courses course ON course.id = cert.course_id
            ORDER BY cert.issue_date DESC, cert.id DESC
        """).fetchall()
        return [{
            "id": row[0], "certificate_code": row[1], "issue_date": row[2],
            "grade_honors": row[3], "student_id": row[4], "student_name": row[5],
            "course_id": row[6], "course_title": row[7],
        } for row in rows]
    finally:
        conn.close()


def get_admin_course_access(admin_session: dict) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT permission.teacher_id, teacher.name, permission.course_id,
                   course.title, course.course_type, permission.granted_at
            FROM teacher_course_permissions permission
            JOIN teachers teacher ON teacher.id = permission.teacher_id
            JOIN courses course ON course.id = permission.course_id
            ORDER BY course.title COLLATE NOCASE, teacher.name COLLATE NOCASE
        """).fetchall()
        return [{
            "teacher_id": row[0], "teacher_name": row[1],
            "course_id": row[2], "course_title": row[3],
            "course_type": row[4], "granted_at": row[5],
        } for row in rows]
    finally:
        conn.close()


def grant_teacher_course_access(
    admin_session: dict, teacher_id: int, course_id: int
) -> None:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if not cursor.execute("SELECT 1 FROM teachers WHERE id = ?", (teacher_id,)).fetchone():
            raise ValueError("The teacher account does not exist.")
        if not cursor.execute("SELECT 1 FROM courses WHERE id = ?", (course_id,)).fetchone():
            raise ValueError("The course does not exist.")
        cursor.execute("""
            INSERT OR IGNORE INTO teacher_course_permissions (teacher_id, course_id)
            VALUES (?, ?)
        """, (teacher_id, course_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def revoke_teacher_course_access(
    admin_session: dict, teacher_id: int, course_id: int
) -> None:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM teacher_course_permissions WHERE teacher_id = ? AND course_id = ?",
            (teacher_id, course_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_admin_course(
    admin_session: dict,
    title: str,
    description: str,
    course_type: str,
    category: str | None = None,
    level: str = "Beginner",
    duration: str = "Self-paced",
    program_code: str | None = None,
    academic_year: str | None = None,
    semester_or_year: str | None = None,
    skill_track: str | None = None,
    icon: str = "📚",
    modules: list | None = None,
    learning_objectives: str = "",
    completion_pct_required: int = 100,
    quiz_pass_pct_required: int = 0,
) -> int:
    _require_admin_session(admin_session)
    values = _teacher_course_values(
        title, description, course_type, category, level, duration,
        program_code, academic_year, semester_or_year, skill_track, icon, modules,
    )
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        slug_base = values[-1]
        slug = slug_base
        suffix = 2
        while cursor.execute("SELECT 1 FROM courses WHERE slug = ?", (slug,)).fetchone():
            slug = f"{slug_base}-{suffix}"
            suffix += 1
        cursor.execute("""
            INSERT INTO courses (
                title, slug, category, level, duration, description, modules_json, icon,
                course_type, program_code, academic_year, semester_or_year, teacher_id,
                is_active, skill_track, publication_status, learning_objectives,
                completion_pct_required, quiz_pass_pct_required
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, 'draft', ?, ?, ?)
        """, (
            values[0], slug, values[7], values[8], values[9], values[1],
            values[11], values[10], values[2], values[3], values[4], values[5],
            values[6], (learning_objectives or "").strip(),
            _validate_percentage(completion_pct_required, "completion"),
            _validate_percentage(quiz_pass_pct_required, "quiz passing"),
        ))
        course_id = cursor.lastrowid
        conn.commit()
        return course_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_admin_course(
    admin_session: dict,
    course_id: int,
    title: str,
    description: str,
    category: str,
    level: str,
    duration: str,
    icon: str = "📚",
    modules: list | None = None,
    learning_objectives: str = "",
    completion_pct_required: int = 100,
    quiz_pass_pct_required: int = 0,
) -> None:
    _require_admin_session(admin_session)
    clean_title = (title or "").strip()
    clean_description = (description or "").strip()
    clean_category = (category or "").strip()
    clean_level = (level or "").strip()
    clean_duration = (duration or "").strip()
    if not all((clean_title, clean_description, clean_category, clean_level, clean_duration)):
        raise ValueError("Course title, description, category, level, and duration are required.")
    modules_json = _serialize_course_modules(modules) if modules is not None else None
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("SELECT id, modules_json FROM courses WHERE id = ?", (course_id,))
        existing = cursor.fetchone()
        if not existing:
            raise ValueError("The course does not exist.")
        cursor.execute("""
            UPDATE courses
            SET title = ?, description = ?, category = ?, level = ?, duration = ?,
                icon = ?, modules_json = ?, learning_objectives = ?,
                completion_pct_required = ?, quiz_pass_pct_required = ?
            WHERE id = ?
        """, (
            clean_title, clean_description, clean_category, clean_level,
            clean_duration, (icon or "").strip() or "📚",
            modules_json if modules_json is not None else existing[1],
            (learning_objectives or "").strip(),
            _validate_percentage(completion_pct_required, "completion"),
            _validate_percentage(quiz_pass_pct_required, "quiz passing"),
            course_id,
        ))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_admin_course_publication(
    admin_session: dict, course_id: int, published: bool
) -> None:
    _require_admin_session(admin_session)
    if type(published) is not bool:
        raise ValueError("Publication status must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT title, description, modules_json FROM courses WHERE id = ? AND is_active = 1",
            (course_id,),
        )
        course = cursor.fetchone()
        if not course:
            raise ValueError("The course does not exist or is archived.")
        if published:
            cursor.execute("""
                SELECT COUNT(*) FROM course_chapters ch
                JOIN course_topics topic ON topic.chapter_id = ch.id
                WHERE ch.course_id = ? AND ch.is_active = 1 AND topic.is_active = 1
            """, (course_id,))
            topic_count = cursor.fetchone()[0]
            has_modules = bool(json.loads(course[2]) if course[2] else [])
            if not course[0].strip() or not course[1].strip() or not (has_modules or topic_count):
                raise ValueError("Add course content before publishing.")
        cursor.execute("""
            UPDATE courses SET publication_status = ?
            WHERE id = ?
        """, ("published" if published else "draft", course_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_admin_course_active(
    admin_session: dict, course_id: int, is_active: bool
) -> None:
    _require_admin_session(admin_session)
    if type(is_active) is not bool:
        raise ValueError("Course active status must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE courses SET is_active = ? WHERE id = ?",
            (int(is_active), course_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("The course does not exist.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_admin_course(admin_session: dict, course_id: int) -> None:
    """Delete only an unused course; retain all courses with learning history."""
    _require_admin_session(admin_session)
    dependent_tables = (
        ("enrollments", "course_id"),
        ("lesson_resources", "course_id"),
        ("assignments", "course_id"),
        ("certificates", "course_id"),
        ("course_chapters", "course_id"),
    )
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if not cursor.execute("SELECT 1 FROM courses WHERE id = ?", (course_id,)).fetchone():
            raise ValueError("The course does not exist.")
        for table_name, column_name in dependent_tables:
            if cursor.execute(
                f"SELECT 1 FROM {table_name} WHERE {column_name} = ? LIMIT 1",
                (course_id,),
            ).fetchone():
                raise ValueError(
                    "This course has learning history or content linked to it. "
                    "Archive it instead to preserve records."
                )
        cursor.execute(
            "DELETE FROM teacher_course_permissions WHERE course_id = ?",
            (course_id,),
        )
        cursor.execute("DELETE FROM courses WHERE id = ?", (course_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _normalize_course_details(
    course_type: str,
    program_code: str | None,
    academic_year: str | None,
    semester_or_year: str | None,
    skill_track: str | None,
):
    selected_type = (course_type or "").strip().lower()
    if selected_type not in COURSE_TYPES[1:]:
        raise ValueError("New teacher-managed courses must be academic or skill-based.")

    program = _normalize_program_code(program_code)
    year = (academic_year or "").strip() or None
    period = (semester_or_year or "").strip() or None
    track = (skill_track or "").strip() or None

    if selected_type == "academic":
        if not program:
            raise ValueError("Academic courses require an academic program.")
        if not year or not period:
            raise ValueError("Academic courses require an academic year and semester/year.")
        if track:
            raise ValueError("Academic courses cannot be assigned a skill-based track.")
    else:
        if program or year or period:
            raise ValueError("Skill-based courses cannot be assigned academic program details.")
        if not track:
            raise ValueError("Skill-based courses require a skill track.")

    return selected_type, program, year, period, track


def _serialize_course_modules(modules: list | None) -> str:
    if modules is None:
        return "[]"
    if not isinstance(modules, list):
        raise ValueError("Course modules must be supplied as a list.")
    module_ids = set()
    for module in modules:
        if (
            not isinstance(module, dict)
            or type(module.get("id")) is not int
            or module["id"] < 1
            or not str(module.get("title", "")).strip()
            or module["id"] in module_ids
        ):
            raise ValueError("Each course module needs a unique positive ID and a title.")
        module_ids.add(module["id"])
    return json.dumps(modules, ensure_ascii=False)


def _assert_teacher_can_manage_course(
    cursor, teacher_id: int, program_code: str | None, course_id: int | None = None
):
    cursor.execute("SELECT 1 FROM teachers WHERE id = ?", (teacher_id,))
    if not cursor.fetchone():
        raise ValueError("The teacher account does not exist.")
    explicitly_granted = False
    if course_id is not None:
        cursor.execute("""
            SELECT c.teacher_id, c.course_type, c.program_code,
                   EXISTS (
                       SELECT 1 FROM teacher_course_permissions permission
                       WHERE permission.teacher_id = ? AND permission.course_id = c.id
                   )
            FROM courses c
            WHERE c.id = ?
        """, (teacher_id, course_id))
        course = cursor.fetchone()
        if not course or (course[0] != teacher_id and not course[3]):
            raise PermissionError("The teacher is not authorized to access this course.")
        explicitly_granted = bool(course[3])
        program_code = course[2]
        if course[1] == "legacy" and not explicitly_granted and course[0] != teacher_id:
            raise PermissionError("The teacher is not authorized to access this legacy course.")
    if program_code and not explicitly_granted:
        cursor.execute("""
            SELECT 1
            FROM teacher_program_permissions
            WHERE teacher_id = ? AND program_code = ?
        """, (teacher_id, program_code))
        if not cursor.fetchone():
            raise PermissionError("The teacher is not assigned to this academic program.")


def _course_record(row):
    result = {
        "id": row[0],
        "title": row[1],
        "slug": row[2],
        "category": row[3],
        "level": row[4],
        "duration": row[5],
        "description": row[6],
        "modules": json.loads(row[7]),
        "icon": row[8],
        "course_type": row[9],
        "program_code": row[10],
        "academic_year": row[11],
        "semester_or_year": row[12],
        "teacher_id": row[13],
        "is_active": bool(row[14]),
        "skill_track": row[15],
        "publication_status": row[16],
        "learning_objectives": row[17],
        "completion_pct_required": row[18],
        "quiz_pass_pct_required": row[19],
        "teacher_name": row[20] if len(row) > 20 else None,
    }
    if len(row) > 23:
        result.update({
            "progress_pct": row[21] or 0,
            "completed_modules": _read_module_progress(row[22])[0],
            "is_enrolled": row[23] is not None,
        })
    else:
        result.update({
            "progress_pct": 0,
            "completed_modules": [],
            "is_enrolled": False,
        })
    return result


COURSE_SELECT_FIELDS = """
    c.id, c.title, c.slug, c.category, c.level, c.duration, c.description,
    c.modules_json, c.icon, c.course_type, c.program_code, c.academic_year,
    c.semester_or_year, c.teacher_id, c.is_active, c.skill_track,
    c.publication_status, c.learning_objectives, c.completion_pct_required,
    c.quiz_pass_pct_required, t.name
"""


def get_teacher_courses(teacher_id: int):
    """Return owned and administrator-granted courses, including inactive courses."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        f"""
        SELECT {COURSE_SELECT_FIELDS}
        FROM courses c
        LEFT JOIN teachers t ON t.id = c.teacher_id
        WHERE (
              (
                  c.teacher_id = ?
                  AND (
                      c.course_type != 'academic'
                      OR EXISTS (
                          SELECT 1 FROM teacher_program_permissions p
                          WHERE p.teacher_id = c.teacher_id
                            AND p.program_code = c.program_code
                      )
                  )
              )
              OR EXISTS (
                  SELECT 1 FROM teacher_course_permissions permission
                  WHERE permission.teacher_id = ? AND permission.course_id = c.id
              )
        )
        ORDER BY c.id
        """,
        (teacher_id, teacher_id),
    )
    rows = cursor.fetchall()
    conn.close()
    return [_course_record(row) for row in rows]


def get_courses_for_student(student_id: int):
    """Return active legacy/skill courses and academic courses matching the learner profile."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT learner_category, program_code, academic_year, semester_or_year
        FROM student_academic_profiles
        WHERE student_id = ?
    """, (student_id,))
    profile = cursor.fetchone()
    academic_program = profile[1] if profile and profile[1] in ACADEMIC_PROGRAMS else None
    show_open_skill_catalog = 1

    cursor.execute(f"""
        SELECT {COURSE_SELECT_FIELDS},
               e.progress_pct, e.completed_modules, e.course_id
        FROM courses c
        LEFT JOIN teachers t ON t.id = c.teacher_id
        LEFT JOIN enrollments e ON e.course_id = c.id AND e.student_id = ?
        WHERE c.is_active = 1 AND c.publication_status = 'published'
          AND (
            EXISTS (
              SELECT 1 FROM enrollments e2
              WHERE e2.course_id = c.id AND e2.student_id = ?
            )
            OR (c.course_type IN ('legacy', 'skill') AND ? = 1)
            OR (
                c.course_type = 'academic'
                AND CAST(? AS TEXT) IS NOT NULL
                AND c.program_code = ?
                AND c.program_code NOT IN ('BSc', 'BA')
            )
          )
        ORDER BY c.id
    """, (
        student_id,
        student_id,
        show_open_skill_catalog,
        academic_program,
        academic_program,
    ))
    rows = cursor.fetchall()
    courses = []
    for row in rows:
        course = _course_record(row)
        if row[23] is not None:
            completed_ids, _ = _read_module_progress(row[22])
            detail = _course_progress_detail(
                cursor, student_id, row[0], json.loads(row[7]), completed_ids
            )
            course["progress_pct"] = detail["progress_pct"]
            course["topic_completed"] = detail["topic_completed"]
            course["topic_total"] = detail["topic_total"]
            course["module_completed"] = detail["module_completed"]
            course["module_total"] = detail["module_total"]
        courses.append(course)
    conn.close()
    return courses


def _teacher_course_values(
    title: str,
    description: str,
    course_type: str,
    category: str | None,
    level: str,
    duration: str,
    program_code: str | None,
    academic_year: str | None,
    semester_or_year: str | None,
    skill_track: str | None,
    icon: str,
    modules: list | None,
):
    clean_title = (title or "").strip()
    clean_description = (description or "").strip()
    clean_level = (level or "").strip()
    clean_duration = (duration or "").strip()
    clean_icon = (icon or "").strip() or "📚"
    if not clean_title or not clean_description:
        raise ValueError("Course title and description are required.")
    if not clean_level or not clean_duration:
        raise ValueError("Course level and duration are required.")

    selected_type, program, year, period, track = _normalize_course_details(
        course_type, program_code, academic_year, semester_or_year, skill_track
    )
    clean_category = (category or "").strip() or (
        "Academic" if selected_type == "academic" else track
    )
    modules_json = _serialize_course_modules(modules)
    slug_base = re.sub(r"[^a-z0-9]+", "-", clean_title.casefold()).strip("-")
    if not slug_base:
        raise ValueError("Course title must contain letters or numbers.")
    return (
        clean_title,
        clean_description,
        selected_type,
        program,
        year,
        period,
        track,
        clean_category,
        clean_level,
        clean_duration,
        clean_icon,
        modules_json,
        slug_base,
    )


def create_teacher_course(
    teacher_id: int,
    title: str,
    description: str,
    course_type: str,
    category: str | None = None,
    level: str = "Beginner",
    duration: str = "Self-paced",
    program_code: str | None = None,
    academic_year: str | None = None,
    semester_or_year: str | None = None,
    skill_track: str | None = None,
    icon: str = "📚",
    modules: list | None = None,
    learning_objectives: str = "",
    completion_pct_required: int = 100,
    quiz_pass_pct_required: int = 0,
):
    """Create a teacher-owned academic or skill course after authorization checks."""
    values = _teacher_course_values(
        title, description, course_type, category, level, duration,
        program_code, academic_year, semester_or_year, skill_track, icon, modules,
    )
    (
        clean_title, clean_description, selected_type, program, year, period,
        track, clean_category, clean_level, clean_duration, clean_icon,
        modules_json, slug_base,
    ) = values

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_can_manage_course(cursor, teacher_id, program)
        slug = slug_base
        suffix = 2
        while True:
            cursor.execute("SELECT 1 FROM courses WHERE slug = ?", (slug,))
            if not cursor.fetchone():
                break
            slug = f"{slug_base}-{suffix}"
            suffix += 1
        cursor.execute("""
            INSERT INTO courses (
                title, slug, category, level, duration, description, modules_json, icon,
                course_type, program_code, academic_year, semester_or_year, teacher_id,
                is_active, skill_track, publication_status, learning_objectives,
                completion_pct_required, quiz_pass_pct_required
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'draft', ?, ?, ?)
        """, (
            clean_title, slug, clean_category, clean_level, clean_duration,
            clean_description, modules_json, clean_icon, selected_type, program,
            year, period, teacher_id, track, (learning_objectives or "").strip(),
            _validate_percentage(completion_pct_required, "completion"),
            _validate_percentage(quiz_pass_pct_required, "quiz passing"),
        ))
        course_id = cursor.lastrowid
        cursor.execute("SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        _tn = cursor.fetchone()
        _insert_admin_notification(
            cursor, "course_created",
            f"Course created: {clean_title}",
            f"{(_tn[0] if _tn else 'A teacher')} created course "
            f"\"{clean_title}\" ({selected_type}).",
            actor_type="teacher", actor_name=_tn[0] if _tn else "",
            related_teacher_id=teacher_id)
        conn.commit()
        return course_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_teacher_course(
    teacher_id: int,
    course_id: int,
    title: str,
    description: str,
    course_type: str,
    category: str | None = None,
    level: str = "Beginner",
    duration: str = "Self-paced",
    program_code: str | None = None,
    academic_year: str | None = None,
    semester_or_year: str | None = None,
    skill_track: str | None = None,
    icon: str = "📚",
    modules: list | None = None,
    learning_objectives: str = "",
    completion_pct_required: int = 100,
    quiz_pass_pct_required: int = 0,
):
    """Update an accessible course without changing its ID, slug, or enrollment links."""
    values = _teacher_course_values(
        title, description, course_type, category, level, duration,
        program_code, academic_year, semester_or_year, skill_track, icon, modules,
    )
    (
        clean_title, clean_description, selected_type, program, year, period,
        track, clean_category, clean_level, clean_duration, clean_icon,
        modules_json, _,
    ) = values

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT course_type, teacher_id, modules_json, program_code "
            "FROM courses WHERE id = ?",
            (course_id,),
        )
        existing = cursor.fetchone()
        if not existing or existing[0] == "legacy":
            raise PermissionError("The teacher cannot manage this course.")
        _assert_teacher_can_manage_course(
            cursor, teacher_id, existing[3], course_id
        )
        if program:
            cursor.execute("""
                SELECT 1 FROM teacher_program_permissions
                WHERE teacher_id = ? AND program_code = ?
            """, (teacher_id, program))
            has_program_access = cursor.fetchone()
            cursor.execute("""
                SELECT 1 FROM teacher_course_permissions
                WHERE teacher_id = ? AND course_id = ?
            """, (teacher_id, course_id))
            has_course_access = cursor.fetchone()
            if not has_program_access and not has_course_access:
                raise PermissionError("The teacher is not assigned to this academic program.")
        updated_modules = modules_json if modules is not None else existing[2]
        cursor.execute("""
            UPDATE courses
            SET title = ?, category = ?, level = ?, duration = ?, description = ?,
                modules_json = ?, icon = ?, course_type = ?, program_code = ?,
                academic_year = ?, semester_or_year = ?, skill_track = ?,
                learning_objectives = ?, completion_pct_required = ?,
                quiz_pass_pct_required = ?
            WHERE id = ?
        """, (
            clean_title, clean_category, clean_level, clean_duration,
            clean_description, updated_modules, clean_icon, selected_type,
            program, year, period, track, (learning_objectives or "").strip(),
            _validate_percentage(completion_pct_required, "completion"),
            _validate_percentage(quiz_pass_pct_required, "quiz passing"),
            course_id,
        ))
        if cursor.rowcount != 1:
            raise PermissionError("The teacher cannot manage this course.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_teacher_course_active(teacher_id: int, course_id: int, is_active: bool):
    """Activate or archive an accessible course without deleting related records."""
    if not isinstance(is_active, bool):
        raise ValueError("Course active status must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT course_type, program_code
            FROM courses
            WHERE id = ? AND course_type != 'legacy'
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise PermissionError("The teacher cannot manage this course.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[1], course_id)
        cursor.execute("""
            UPDATE courses
            SET is_active = ?
            WHERE id = ? AND course_type != 'legacy'
        """, (int(is_active), course_id))
        if cursor.rowcount != 1:
            raise PermissionError("The teacher cannot manage this course.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _validate_percentage(value: int, label: str) -> int:
    if type(value) is not int or not 0 <= value <= 100:
        raise ValueError(f"{label.title()} percentage must be between 0 and 100.")
    if label == "completion" and value == 0:
        raise ValueError("Completion percentage must be greater than zero.")
    return value


def publish_teacher_course(teacher_id: int, course_id: int) -> None:
    """Publish a valid course the teacher owns or has explicit access to."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT course_type, program_code, title, description, learning_objectives, is_active
            FROM courses
            WHERE id = ? AND course_type != 'legacy'
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise PermissionError("The teacher cannot publish this course.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[1], course_id)
        if not course[5]:
            raise ValueError("Restore the archived course before publishing.")
        if not all(value and value.strip() for value in (course[2], course[3])):
            raise ValueError("A course title and description are required before publishing.")
        if not course[4] or not course[4].strip():
            raise ValueError("Add course learning objectives before publishing.")
        cursor.execute("""
            SELECT COUNT(*), SUM(
                CASE WHEN LENGTH(TRIM(t.title)) > 0
                       AND (LENGTH(TRIM(t.notes)) > 0 OR LENGTH(TRIM(t.description)) > 0)
                     THEN 1 ELSE 0 END
            )
            FROM course_chapters ch
            JOIN course_topics t ON t.chapter_id = ch.id AND t.is_active = 1
            WHERE ch.course_id = ? AND ch.is_active = 1
        """, (course_id,))
        topic_count, content_count = cursor.fetchone()
        if not topic_count or topic_count != content_count:
            raise ValueError(
                "Add at least one active chapter and topic with notes or a description."
            )
        cursor.execute("""
            SELECT COUNT(*)
            FROM topic_quizzes q
            JOIN course_topics t ON t.id = q.topic_id AND t.is_active = 1
            JOIN course_chapters ch ON ch.id = t.chapter_id AND ch.is_active = 1
            WHERE ch.course_id = ? AND q.is_active = 1
        """, (course_id,))
        quiz_count = cursor.fetchone()[0]
        cursor.execute(
            "SELECT quiz_pass_pct_required FROM courses WHERE id = ?",
            (course_id,),
        )
        if cursor.fetchone()[0] and not quiz_count:
            raise ValueError("Add at least one active topic quiz before publishing.")
        cursor.execute("""
            UPDATE courses SET publication_status = 'published'
            WHERE id = ?
        """, (course_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def unpublish_teacher_course(teacher_id: int, course_id: int) -> None:
    """Return an accessible course to draft without deleting student records."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT course_type, program_code
            FROM courses
            WHERE id = ? AND course_type != 'legacy'
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise PermissionError("The teacher cannot manage this course.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[1], course_id)
        cursor.execute("""
            UPDATE courses SET publication_status = 'draft'
            WHERE id = ?
        """, (course_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _assert_teacher_owns_topic(cursor, teacher_id: int, topic_id: int):
    cursor.execute("""
        SELECT c.id, c.course_type, c.program_code
        FROM course_topics t
        JOIN course_chapters ch ON ch.id = t.chapter_id
        JOIN courses c ON c.id = ch.course_id
        WHERE t.id = ?
    """, (topic_id,))
    course = cursor.fetchone()
    if not course or course[1] == "legacy":
        raise PermissionError("The teacher cannot manage this topic.")
    _assert_teacher_can_manage_course(cursor, teacher_id, course[2], course[0])
    return course[0]


def create_course_chapter(
    teacher_id: int,
    course_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
) -> int:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Chapter title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT course_type, program_code
            FROM courses
            WHERE id = ? AND (
                teacher_id = ? OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = courses.id
                )
            )
        """, (course_id, teacher_id, teacher_id))
        course = cursor.fetchone()
        if not course or course[0] == "legacy":
            raise PermissionError("The teacher cannot manage this course.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[1], course_id)
        cursor.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM course_chapters WHERE course_id = ?",
            (course_id,),
        )
        position = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO course_chapters (course_id, title, description, learning_objectives, position)
            VALUES (?, ?, ?, ?, ?)
        """, (
            course_id, clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), position,
        ))
        chapter_id = cursor.lastrowid
        conn.commit()
        return chapter_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_course_chapter(
    teacher_id: int,
    chapter_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
) -> None:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Chapter title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id
            FROM course_chapters ch JOIN courses c ON c.id = ch.course_id
            WHERE ch.id = ? AND c.course_type != 'legacy' AND (
                c.teacher_id = ? OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = c.id
                )
            )
        """, (chapter_id, teacher_id, teacher_id))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The teacher cannot manage this chapter.")
        cursor.execute("SELECT course_type, program_code FROM courses WHERE id = ?", (row[0],))
        course = cursor.fetchone()
        _assert_teacher_can_manage_course(cursor, teacher_id, course[1], row[0])
        cursor.execute("""
            UPDATE course_chapters
            SET title = ?, description = ?, learning_objectives = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), chapter_id,
        ))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_course_chapter(teacher_id: int, chapter_id: int) -> None:
    """Archive a chapter and its topics while retaining historical attempts/progress."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.course_type, c.program_code
            FROM course_chapters ch JOIN courses c ON c.id = ch.course_id
            WHERE ch.id = ? AND c.course_type != 'legacy' AND (
                c.teacher_id = ? OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = c.id
                )
            )
        """, (chapter_id, teacher_id, teacher_id))
        course = cursor.fetchone()
        if not course:
            raise PermissionError("The teacher cannot manage this chapter.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[2], course[0])
        cursor.execute(
            "UPDATE course_chapters SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (chapter_id,),
        )
        cursor.execute(
            "UPDATE course_topics SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE chapter_id = ?",
            (chapter_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_course_topic(
    teacher_id: int,
    chapter_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
    notes: str = "",
    important_concepts: str = "",
) -> int:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Topic title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id
            FROM course_chapters ch JOIN courses c ON c.id = ch.course_id
            WHERE ch.id = ? AND ch.is_active = 1
              AND c.course_type != 'legacy' AND (
                  c.teacher_id = ? OR EXISTS (
                      SELECT 1 FROM teacher_course_permissions permission
                      WHERE permission.teacher_id = ? AND permission.course_id = c.id
                  )
              )
        """, (chapter_id, teacher_id, teacher_id))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The teacher cannot manage this chapter.")
        cursor.execute("SELECT course_type, program_code FROM courses WHERE id = ?", (row[0],))
        course = cursor.fetchone()
        _assert_teacher_can_manage_course(cursor, teacher_id, course[1], row[0])
        cursor.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM course_topics WHERE chapter_id = ?",
            (chapter_id,),
        )
        position = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO course_topics (
                chapter_id, title, description, learning_objectives, notes,
                important_concepts, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            chapter_id, clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), (notes or "").strip(),
            (important_concepts or "").strip(), position,
        ))
        topic_id = cursor.lastrowid
        conn.commit()
        return topic_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_teacher_course_with_outline(
    teacher_id: int,
    title: str,
    description: str,
    course_type: str,
    chapters: list[dict],
    category: str | None = None,
    level: str = "Beginner",
    duration: str = "Self-paced",
    program_code: str | None = None,
    academic_year: str | None = None,
    semester_or_year: str | None = None,
    skill_track: str | None = None,
    icon: str = "📚",
    learning_objectives: str = "",
    completion_pct_required: int = 100,
    quiz_pass_pct_required: int = 0,
) -> int:
    """Create an entire reviewed-later course outline atomically as a draft."""
    values = _teacher_course_values(
        title, description, course_type, category, level, duration,
        program_code, academic_year, semester_or_year, skill_track, icon, [],
    )
    if not isinstance(chapters, list) or not chapters:
        raise ValueError("A course draft needs at least one chapter.")
    completion_pct_required = _validate_percentage(
        completion_pct_required, "completion"
    )
    quiz_pass_pct_required = _validate_percentage(
        quiz_pass_pct_required, "quiz passing"
    )

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_can_manage_course(cursor, teacher_id, values[3])
        duplicate = cursor.execute("""
            SELECT id FROM courses
            WHERE teacher_id = ? AND lower(trim(title)) = lower(trim(?))
            LIMIT 1
        """, (teacher_id, values[0])).fetchone()
        if duplicate:
            raise ValueError(
                f"You already have a course named '{values[0]}' "
                f"(course #{duplicate[0]}). Update that course instead of creating a duplicate."
            )
        slug_base = values[-1]
        slug = slug_base
        suffix = 2
        while cursor.execute("SELECT 1 FROM courses WHERE slug = ?", (slug,)).fetchone():
            slug = f"{slug_base}-{suffix}"
            suffix += 1
        cursor.execute("""
            INSERT INTO courses (
                title, slug, category, level, duration, description, modules_json, icon,
                course_type, program_code, academic_year, semester_or_year, teacher_id,
                is_active, skill_track, publication_status, learning_objectives,
                completion_pct_required, quiz_pass_pct_required
            ) VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?, 1, ?, 'draft', ?, ?, ?)
        """, (
            values[0], slug, values[7], values[8], values[9], values[1], values[10],
            values[2], values[3], values[4], values[5], teacher_id, values[6],
            (learning_objectives or "").strip(), completion_pct_required,
            quiz_pass_pct_required,
        ))
        course_id = cursor.lastrowid

        for chapter_position, chapter in enumerate(chapters):
            if not isinstance(chapter, dict):
                raise ValueError("Each chapter must be a structured object.")
            chapter_title = str(chapter.get("title", "")).strip()
            topics = chapter.get("topics")
            if not chapter_title or not isinstance(topics, list):
                raise ValueError("Each chapter needs a title and topic list.")
            cursor.execute("""
                INSERT INTO course_chapters (
                    course_id, title, description, learning_objectives, position
                ) VALUES (?, ?, ?, ?, ?)
            """, (
                course_id, chapter_title, str(chapter.get("description", "")).strip(),
                str(chapter.get("learning_objectives", "")).strip(), chapter_position,
            ))
            chapter_id = cursor.lastrowid
            for topic_position, topic in enumerate(topics):
                if not isinstance(topic, dict):
                    raise ValueError("Each topic must be a structured object.")
                topic_title = str(topic.get("title", "")).strip()
                notes = str(topic.get("notes", "")).strip()
                topic_description = str(topic.get("description", "")).strip()
                if not topic_title:
                    raise ValueError("Each topic needs a title.")
                cursor.execute("""
                    INSERT INTO course_topics (
                        chapter_id, title, description, learning_objectives, notes,
                        important_concepts, position
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    chapter_id, topic_title, topic_description,
                    str(topic.get("learning_objectives", "")).strip(), notes,
                    str(topic.get("important_concepts", "")).strip(), topic_position,
                ))
                topic_id = cursor.lastrowid
                materials = topic.get("learning_materials", [])
                if not isinstance(materials, list):
                    raise ValueError("Topic learning materials must be a list.")
                for material in materials:
                    material_title = str(material.get("title", "") if isinstance(material, dict) else material).strip()
                    material_content = str(material.get("content", "") if isinstance(material, dict) else material).strip()
                    if material_title and material_content:
                        cursor.execute("""
                            INSERT INTO topic_resources (
                                topic_id, resource_type, title, mime_type, content
                            ) VALUES (?, 'reading', ?, 'text/plain', ?)
                        """, (topic_id, material_title, material_content.encode("utf-8")))
                suggestions = topic.get("youtube_search_suggestions", [])
                if not isinstance(suggestions, list):
                    raise ValueError("Video search suggestions must be a list.")
                for suggestion in suggestions:
                    query = str(suggestion).strip()
                    if query:
                        cursor.execute("""
                            INSERT INTO topic_resources (
                                topic_id, resource_type, title, mime_type, content
                            ) VALUES (?, 'reading', ?, 'text/plain', ?)
                        """, (
                            topic_id, f"YouTube search suggestion: {query}",
                            f"Search YouTube for: {query}".encode("utf-8"),
                        ))
                questions = topic.get("quiz_questions", [])
                if questions:
                    if not isinstance(questions, list):
                        raise ValueError("Topic quiz questions must be a list.")
                    normalized_questions = []
                    for question in questions:
                        prompt = str(question.get("prompt", "")).strip()
                        options = question.get("options")
                        if isinstance(options, dict):
                            options = [
                                {"id": str(key), "text": str(value).strip()}
                                for key, value in options.items()
                            ]
                        if not isinstance(options, list) or len(options) < 2:
                            raise ValueError("Each generated quiz question needs at least two options.")
                        clean_options = []
                        option_ids = set()
                        for option in options:
                            if not isinstance(option, dict):
                                raise ValueError("Quiz options must include IDs and text.")
                            option_id = str(option.get("id", "")).strip()
                            option_text = str(option.get("text", "")).strip()
                            if not option_id or not option_text or option_id in option_ids:
                                raise ValueError("Generated quiz options are invalid.")
                            option_ids.add(option_id)
                            clean_options.append({"id": option_id, "text": option_text})
                        correct = str(question.get("correct_answer", "")).strip()
                        marks = question.get("marks", 1)
                        if (
                            not prompt or correct not in option_ids
                            or type(marks) is not int or marks < 1
                        ):
                            raise ValueError("Generated quiz question has an invalid answer or score.")
                        normalized_questions.append((
                            prompt, json.dumps(clean_options, ensure_ascii=False), correct,
                            str(question.get("explanation", "")).strip(), marks,
                        ))
                    cursor.execute("""
                        INSERT INTO topic_quizzes (topic_id, title, passing_pct)
                        VALUES (?, ?, 70)
                    """, (topic_id, f"{topic_title} Quiz"))
                    quiz_id = cursor.lastrowid
                    cursor.executemany("""
                        INSERT INTO topic_quiz_questions (
                            quiz_id, prompt, options_json, correct_answer,
                            explanation, marks, position
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, [
                        (quiz_id, *question, position)
                        for position, question in enumerate(normalized_questions)
                    ])
        cursor.execute("SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        _tn = cursor.fetchone()
        _insert_admin_notification(
            cursor, "course_created",
            f"Course created: {values[0]}",
            f"{(_tn[0] if _tn else 'A teacher')} created course "
            f"\"{values[0]}\" with structured outline ({values[2]}).",
            actor_type="teacher", actor_name=_tn[0] if _tn else "",
            related_teacher_id=teacher_id)
        conn.commit()
        return course_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_course_topic(
    teacher_id: int,
    topic_id: int,
    title: str,
    description: str = "",
    learning_objectives: str = "",
    notes: str = "",
    important_concepts: str = "",
) -> None:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Topic title is required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_owns_topic(cursor, teacher_id, topic_id)
        cursor.execute("""
            UPDATE course_topics
            SET title = ?, description = ?, learning_objectives = ?, notes = ?,
                important_concepts = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            clean_title, (description or "").strip(),
            (learning_objectives or "").strip(), (notes or "").strip(),
            (important_concepts or "").strip(), topic_id,
        ))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_course_topic(teacher_id: int, topic_id: int) -> None:
    """Archive a topic without erasing quiz attempts, resources, or progress."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_owns_topic(cursor, teacher_id, topic_id)
        cursor.execute(
            "UPDATE course_topics SET is_active = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (topic_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def reorder_course_chapters(teacher_id: int, course_id: int, chapter_ids: list[int]) -> None:
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT course_type, program_code, is_active FROM courses
            WHERE id = ? AND (
                teacher_id = ? OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = courses.id
                )
            )
        """, (course_id, teacher_id, teacher_id))
        course = cursor.fetchone()
        if not course or course[0] == "legacy":
            raise PermissionError("The teacher cannot manage this course.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[1], course_id)
        cursor.execute(
            "SELECT id FROM course_chapters WHERE course_id = ? AND is_active = 1",
            (course_id,),
        )
        existing = {row[0] for row in cursor.fetchall()}
        if not isinstance(chapter_ids, list) or set(chapter_ids) != existing or len(chapter_ids) != len(existing):
            raise ValueError("Reordering must include each active chapter exactly once.")
        cursor.executemany(
            "UPDATE course_chapters SET position = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            [(position, chapter_id) for position, chapter_id in enumerate(chapter_ids)],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def reorder_course_topics(teacher_id: int, chapter_id: int, topic_ids: list[int]) -> None:
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.course_type, c.program_code
            FROM course_chapters ch JOIN courses c ON c.id = ch.course_id
            WHERE ch.id = ? AND (
                c.teacher_id = ? OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = c.id
                )
            )
        """, (chapter_id, teacher_id, teacher_id))
        course = cursor.fetchone()
        if not course or course[1] == "legacy":
            raise PermissionError("The teacher cannot manage this chapter.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[2], course[0])
        cursor.execute(
            "SELECT id FROM course_topics WHERE chapter_id = ? AND is_active = 1",
            (chapter_id,),
        )
        existing = {row[0] for row in cursor.fetchall()}
        if not isinstance(topic_ids, list) or set(topic_ids) != existing or len(topic_ids) != len(existing):
            raise ValueError("Reordering must include each active topic exactly once.")
        cursor.executemany(
            "UPDATE course_topics SET position = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            [(position, topic_id) for position, topic_id in enumerate(topic_ids)],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_topic_resource(
    teacher_id: int,
    topic_id: int,
    resource_type: str,
    title: str,
    url: str | None = None,
    original_filename: str | None = None,
    mime_type: str | None = None,
    content: bytes | None = None,
    category: str | None = None,
) -> int:
    resource_type = (resource_type or "").strip().lower()
    clean_title = (title or "").strip()
    valid_categories = {"notes", "videos", "examples", "exercises"}
    clean_category = (category or "").strip().lower()
    if clean_category and clean_category not in valid_categories:
        raise ValueError("Category must be one of: Notes, Videos, Examples, Exercises.")
    if resource_type not in {"link", "video", "document", "reading"} or not clean_title:
        raise ValueError("Choose a supported resource type and enter its title.")
    clean_url = (url or "").strip() or None
    filename = (original_filename or "").strip() or None
    clean_mime = (mime_type or "").strip().lower() or None
    if resource_type in {"link", "video"}:
        if not clean_url or not clean_url.startswith("https://"):
            raise ValueError("Learning links must use HTTPS.")
        if content:
            raise ValueError("Link resources cannot include file data.")
    elif content and resource_type == "document":
        if len(content) > 10 * 1024 * 1024:
            raise ValueError("Uploaded resources must be 10 MB or smaller.")
        if not filename or clean_mime not in {"application/pdf", "text/plain"}:
            raise ValueError("Upload a PDF or plain-text learning document.")
        clean_url = None
    elif content and resource_type == "reading":
        if len(content) > 1024 * 1024:
            raise ValueError("Reading material must be 1 MB or smaller.")
        clean_mime = "text/plain"
        clean_url = None
    else:
        raise ValueError("Document resources need an uploaded file.")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_owns_topic(cursor, teacher_id, topic_id)
        cursor.execute("""
            INSERT INTO topic_resources (
                topic_id, resource_type, title, url, original_filename, mime_type, content, category
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (topic_id, resource_type, clean_title, clean_url, filename, clean_mime, content, clean_category or None))
        resource_id = cursor.lastrowid
        conn.commit()
        return resource_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_topic_resource(teacher_id: int, resource_id: int) -> None:
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT topic_id FROM topic_resources WHERE id = ?",
            (resource_id,),
        )
        row = cursor.fetchone()
        if not row:
            raise ValueError("The learning resource does not exist.")
        _assert_teacher_owns_topic(cursor, teacher_id, row[0])
        cursor.execute("DELETE FROM topic_resources WHERE id = ?", (resource_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# SEQUENTIAL TOPIC PROGRESSION (student-facing rules)
# -------------------------------------------------------------

# Platform mastery floor: a topic quiz must be passed at >= 80% for the
# topic to count as completed. A stricter teacher-configured passing_pct
# is still honored — the effective threshold is the higher of the two.
_TOPIC_MASTERY_MIN_PCT = 80


def _topic_mastery_threshold(passing_pct) -> int:
    return max(int(passing_pct or 0), _TOPIC_MASTERY_MIN_PCT)


def _ordered_active_topic_ids(cursor, course_id):
    """Active topic ids of a course in syllabus order (chapter, then topic)."""
    cursor.execute("""
        SELECT t.id
        FROM course_topics t
        JOIN course_chapters ch ON ch.id = t.chapter_id
        WHERE ch.course_id = ? AND ch.is_active = 1 AND t.is_active = 1
        ORDER BY ch.position, ch.id, t.position, t.id
    """, (course_id,))
    return [row[0] for row in cursor.fetchall()]


def _topic_is_unlocked(cursor, student_id, course_id, topic_id) -> bool:
    """First active topic is always unlocked; any later topic requires the
    immediately preceding active topic to be completed by this student."""
    sequence = _ordered_active_topic_ids(cursor, course_id)
    try:
        index = sequence.index(topic_id)
    except ValueError:
        return False
    if index == 0:
        return True
    cursor.execute("""
        SELECT completed FROM topic_progress
        WHERE student_id = ? AND topic_id = ?
    """, (student_id, sequence[index - 1]))
    row = cursor.fetchone()
    return bool(row and row[0])


def _topic_has_active_quiz(cursor, topic_id) -> bool:
    """A topic is quiz-gated only when it has an active quiz that actually
    contains questions; otherwise manual completion stays available."""
    cursor.execute("""
        SELECT 1 FROM topic_quizzes q
        WHERE q.topic_id = ? AND q.is_active = 1
          AND EXISTS (
              SELECT 1 FROM topic_quiz_questions qq WHERE qq.quiz_id = q.id
          )
    """, (topic_id,))
    return cursor.fetchone() is not None


def get_enrollment_id(student_id: int, course_id: int) -> int | None:
    """Return the enrollment id for a student in a course, or None."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT id FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def get_topic_status(student_id: int, course_id: int, topic_id: int) -> str:
    """Return the topic status for a student: locked, available,
    quiz_pending, in_progress, or passed.

    Derived entirely from the database so it survives refreshes and
    logouts.  ``in_progress`` is a session-state-only concept and is
    never returned here — callers should layer it on top.
    """
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT ch.course_id FROM course_topics t
            JOIN course_chapters ch ON ch.id = t.chapter_id
            WHERE t.id = ? AND t.is_active = 1 AND ch.is_active = 1
        """, (topic_id,))
        row = cursor.fetchone()
        if not row:
            return "locked"
        resolved_course_id = row[0]

        if not _topic_is_unlocked(cursor, student_id, resolved_course_id, topic_id):
            return "locked"

        cursor.execute("""
            SELECT completed FROM topic_progress
            WHERE student_id = ? AND topic_id = ?
        """, (student_id, topic_id))
        progress = cursor.fetchone()
        if progress and progress[0]:
            return "passed"

        # Look up enrollment for this student+course (needed for resource progress)
        enrollment_row = cursor.execute("""
            SELECT id FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, resolved_course_id)).fetchone()
        if not enrollment_row:
            return "available"
        enrollment_id = enrollment_row[0]

        # Quiz gating: all four required categories must be present and fully completed
        if not are_all_topic_resources_completed(student_id, enrollment_id, topic_id):
            return "available"

        cursor.execute("""
            SELECT 1 FROM topic_quizzes q
            WHERE q.topic_id = ? AND q.is_active = 1
              AND EXISTS (
                  SELECT 1 FROM topic_quiz_questions qq WHERE qq.quiz_id = q.id
              )
        """, (topic_id,))
        has_quiz = cursor.fetchone() is not None

        if has_quiz:
            return "quiz_pending"
        return "available"
    finally:
        conn.close()


def get_topic_quiz_attempt_count(student_id: int, quiz_id: int) -> int:
    """Return the number of Learning Quiz attempts a student has made
    for a given quiz.  Used to detect refresh-related duplicate attempts."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT COUNT(*) FROM topic_quiz_attempts
            WHERE quiz_id = ? AND student_id = ?
        """, (quiz_id, student_id))
        return int(cursor.fetchone()[0])
    finally:
        conn.close()


def migrate_add_resource_completion_schema() -> dict:
    """Idempotent migration: adds category column to topic_resources and
    creates topic_resource_progress table. Safe to run multiple times.
    Does NOT run at app startup — must be called explicitly.
    SQLite-only: on postgres the canonical schema comes from pg_schema.sql.
    """
    if _db_backend() != "sqlite":
        return {"actions": ["skipped — postgres schema is managed by pg_schema.sql"]}
    actions = []
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        columns = _table_column_names(cursor, "topic_resources")
        if "category" not in columns:
            cursor.execute("ALTER TABLE topic_resources ADD COLUMN category TEXT")
            actions.append("added category column to topic_resources")
        tables = [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        if "topic_resource_progress" not in tables:
            cursor.execute("""
                CREATE TABLE topic_resource_progress (
                    student_id INTEGER NOT NULL,
                    enrollment_id INTEGER NOT NULL,
                    resource_id INTEGER NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
                    completed_at TIMESTAMP,
                    PRIMARY KEY (student_id, enrollment_id, resource_id),
                    FOREIGN KEY (student_id) REFERENCES students(id),
                    FOREIGN KEY (enrollment_id) REFERENCES enrollments(id),
                    FOREIGN KEY (resource_id) REFERENCES topic_resources(id)
                )
            """)
            actions.append("created topic_resource_progress table")
        index_names = [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()]
        if "idx_topic_resource_progress_student" not in index_names:
            cursor.execute("""
                CREATE INDEX idx_topic_resource_progress_student
                ON topic_resource_progress(student_id, completed)
            """)
            actions.append("created idx_topic_resource_progress_student index")
        if "idx_topic_resource_progress_resource" not in index_names:
            cursor.execute("""
                CREATE INDEX idx_topic_resource_progress_resource
                ON topic_resource_progress(resource_id, completed)
            """)
            actions.append("created idx_topic_resource_progress_resource index")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"actions": actions}


def migrate_remedial_plan_completed_status() -> dict:
    """Explicit migration: widen remedial_plans.status CHECK to allow
    'completed' — the terminal state after a passed remedial retest.

    SQLite cannot alter CHECK constraints, so the table is rebuilt with
    identical columns/indexes while preserving every row (foreign_keys
    off during rebuild, foreign_key_check before commit). Plans that
    already have a passed retest attempt are promoted to 'completed'.
    Idempotent. Does NOT run at app startup — must be called explicitly.
    SQLite-only: on postgres the canonical schema comes from pg_schema.sql.
    """
    if _db_backend() != "sqlite":
        return {"actions": ["skipped — postgres schema is managed by pg_schema.sql"]}
    actions = []
    conn = get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='remedial_plans'").fetchone()
        if not row:
            conn.commit()
            return {"actions": ["remedial_plans table missing — skipped"]}
        if "'completed'" in (row[0] or ""):
            conn.commit()
            return {"actions": ["already migrated"]}
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute("""
            CREATE TABLE remedial_plans_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                topic_id INTEGER NOT NULL,
                course_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'lessons_completed', 'completed')),
                current_level INTEGER NOT NULL DEFAULT 1
                    CHECK (current_level BETWEEN 1 AND 3),
                cycle_count INTEGER NOT NULL DEFAULT 0,
                evidence_json TEXT NOT NULL DEFAULT '[]',
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (student_id, topic_id),
                FOREIGN KEY (student_id) REFERENCES students(id),
                FOREIGN KEY (topic_id) REFERENCES course_topics(id),
                FOREIGN KEY (course_id) REFERENCES courses(id)
            )
        """)
        cursor.execute("""
            INSERT INTO remedial_plans_new
                (id, student_id, topic_id, course_id, status, current_level,
                 cycle_count, evidence_json, created_at, updated_at)
            SELECT id, student_id, topic_id, course_id, status, current_level,
                   cycle_count, evidence_json, created_at, updated_at
            FROM remedial_plans
        """)
        cursor.execute("DROP TABLE remedial_plans")
        cursor.execute("ALTER TABLE remedial_plans_new RENAME TO remedial_plans")
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_remedial_plans_student
            ON remedial_plans(student_id, status)
        """)
        cursor.execute("""
            UPDATE remedial_plans
            SET status = 'completed'
            WHERE status = 'lessons_completed'
              AND EXISTS (
                  SELECT 1 FROM remedial_attempts a
                  JOIN remedial_quizzes q ON q.id = a.quiz_id
                  WHERE q.plan_id = remedial_plans.id AND a.passed = 1
              )
        """)
        promoted = cursor.rowcount
        max_id = cursor.execute(
            "SELECT COALESCE(MAX(id), 0) FROM remedial_plans"
        ).fetchone()[0]
        if cursor.execute(
            "SELECT 1 FROM sqlite_sequence WHERE name='remedial_plans'"
        ).fetchone():
            cursor.execute(
                "UPDATE sqlite_sequence SET seq=? WHERE name='remedial_plans'",
                (max_id,))
        else:
            cursor.execute(
                "INSERT INTO sqlite_sequence(name, seq) VALUES('remedial_plans', ?)",
                (max_id,))
        cursor.execute("PRAGMA foreign_key_check")
        conn.commit()
        actions.append("rebuild remedial_plans with 'completed' status")
        if promoted:
            actions.append(
                f"promoted {promoted} plan(s) with passed retests to 'completed'"
            )
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.execute("PRAGMA foreign_keys=ON")
        except sqlite3.Error:
            pass
        conn.close()
    return {"actions": actions}


def mark_topic_resource_completed(student_id: int, enrollment_id: int, resource_id: int) -> None:
    """Mark a topic resource as completed for a specific student+enrollment.

    Enforces:
    - Enrollment belongs to the student.
    - Enrollment belongs to the resource's course.
    - Resource belongs to the exact topic + course.
    - Topic is currently unlocked.
    Raises PermissionError on any violation.
    """
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        enrollment_row = cursor.execute("""
            SELECT e.course_id FROM enrollments e
            WHERE e.id = ? AND e.student_id = ?
        """, (enrollment_id, student_id)).fetchone()
        if not enrollment_row:
            conn.rollback()
            raise PermissionError("Enrollment not found or does not belong to this student.")
        course_id = enrollment_row[0]
        resource_row = cursor.execute("""
            SELECT r.id, t.id, ch.course_id
            FROM topic_resources r
            JOIN course_topics t ON t.id = r.topic_id
            JOIN course_chapters ch ON ch.id = t.chapter_id
            WHERE r.id = ?
        """, (resource_id,)).fetchone()
        if not resource_row:
            conn.rollback()
            raise PermissionError("The learning resource does not exist.")
        resource_course_id = resource_row[2]
        topic_id = resource_row[1]
        if resource_course_id != course_id:
            conn.rollback()
            raise PermissionError("Resource does not belong to this enrollment's course.")
        if not _topic_is_unlocked(cursor, student_id, course_id, topic_id):
            conn.rollback()
            raise PermissionError("Cannot mark resources for a locked topic.")
        cursor.execute("""
            INSERT INTO topic_resource_progress
                (student_id, enrollment_id, resource_id, completed, completed_at)
            VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(student_id, enrollment_id, resource_id) DO UPDATE SET
                completed = 1, completed_at = CURRENT_TIMESTAMP
        """, (student_id, enrollment_id, resource_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_topic_resource_progress(student_id: int, enrollment_id: int, topic_id: int) -> list:
    """Return per-resource completion status for a topic."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        enrollment_row = cursor.execute("""
            SELECT e.course_id FROM enrollments e
            WHERE e.id = ? AND e.student_id = ?
        """, (enrollment_id, student_id)).fetchone()
        if not enrollment_row:
            raise PermissionError("Enrollment not found or does not belong to this student.")
        course_id = enrollment_row[0]
        topic_row = cursor.execute("""
            SELECT t.id FROM course_topics t
            JOIN course_chapters ch ON ch.id = t.chapter_id
            WHERE t.id = ? AND ch.course_id = ?
        """, (topic_id, course_id)).fetchone()
        if not topic_row:
            raise PermissionError("Topic not found or does not belong to this course.")
        rows = cursor.execute("""
            SELECT r.id, r.resource_type, r.title, r.category,
                   COALESCE(p.completed, 0) AS completed
            FROM topic_resources r
            LEFT JOIN topic_resource_progress p
              ON p.resource_id = r.id
             AND p.student_id = ? AND p.enrollment_id = ?
            WHERE r.topic_id = ?
            ORDER BY r.id
        """, (student_id, enrollment_id, topic_id)).fetchall()
        return [{
            "id": row[0], "type": row[1], "title": row[2], "category": row[3],
            "completed": bool(row[4]),
        } for row in rows]
    finally:
        conn.close()


def are_all_topic_resources_completed(student_id: int, enrollment_id: int, topic_id: int, *, cursor=None) -> bool:
    """Return True only when all four required categories are present and
    every resource in each category is completed for this student+enrollment."""
    owns_conn = cursor is None
    conn = get_connection() if owns_conn else None
    try:
        cur = cursor or conn.cursor()
        try:
            rows = cur.execute("""
                SELECT r.category,
                       COUNT(r.id) AS total,
                       SUM(COALESCE(p.completed, 0)) AS completed
                FROM topic_resources r
                LEFT JOIN topic_resource_progress p
                  ON p.resource_id = r.id
                 AND p.student_id = ? AND p.enrollment_id = ?
                WHERE r.topic_id = ?
                GROUP BY r.category
            """, (student_id, enrollment_id, topic_id)).fetchall()
            schema_legacy = False
        except sqlite3.OperationalError:
            schema_legacy = True
            try:
                rows = cur.execute("""
                    SELECT r.category, COUNT(r.id) AS total, 0 AS completed
                    FROM topic_resources r
                    WHERE r.topic_id = ?
                    GROUP BY r.category
                """, (topic_id,)).fetchall()
            except sqlite3.OperationalError:
                rows = cur.execute("""
                    SELECT NULL AS category, COUNT(r.id) AS total, 0 AS completed
                    FROM topic_resources r
                    WHERE r.topic_id = ?
                """, (topic_id,)).fetchall()
        categories = {}
        has_category_data = False
        for row in rows:
            category, total, completed = row
            if category is not None and str(category).strip() != "":
                has_category_data = True
            categories[category] = {"resources": total, "completed": completed or 0}
        # Legacy DBs without resource-completion schema/category data: do not block.
        if schema_legacy and not has_category_data:
            return True
        required = {"notes", "videos", "examples", "exercises"}
        for cat in required:
            if cat not in categories or categories[cat]["resources"] < 1:
                return False
            if categories[cat]["completed"] != categories[cat]["resources"]:
                return False
        return True
    finally:
        if owns_conn and conn is not None:
            conn.close()


def get_topic_resource_category_status(student_id: int, enrollment_id: int, topic_id: int) -> dict:
    """Return per-category completion status for UI display."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        try:
            rows = cursor.execute("""
                SELECT r.category,
                       COUNT(r.id) AS total,
                       SUM(COALESCE(p.completed, 0)) AS completed
                FROM topic_resources r
                LEFT JOIN topic_resource_progress p
                  ON p.resource_id = r.id
                 AND p.student_id = ? AND p.enrollment_id = ?
                WHERE r.topic_id = ?
                GROUP BY r.category
            """, (student_id, enrollment_id, topic_id)).fetchall()
        except sqlite3.OperationalError:
            # Legacy schemas may lack topic_resources.category and/or
            # topic_resource_progress. Fall back to best-effort counts.
            try:
                rows = cursor.execute("""
                    SELECT r.category, COUNT(r.id) AS total, 0 AS completed
                    FROM topic_resources r
                    WHERE r.topic_id = ?
                    GROUP BY r.category
                """, (topic_id,)).fetchall()
            except sqlite3.OperationalError:
                rows = cursor.execute("""
                    SELECT NULL AS category, COUNT(r.id) AS total, 0 AS completed
                    FROM topic_resources r
                    WHERE r.topic_id = ?
                """, (topic_id,)).fetchall()
        categories = {}
        total_resources = 0
        for row in rows:
            category, total, completed = row
            total_resources += int(total or 0)
            categories[category] = {
                "resources": total,
                "completed": completed or 0,
                "missing": total == 0 or (completed or 0) < total,
            }
        required = ["notes", "videos", "examples", "exercises"]
        missing = [cat for cat in required if cat not in categories or categories[cat]["resources"] == 0]
        incomplete = [cat for cat in required if cat in categories and categories[cat]["completed"] != categories[cat]["resources"]]
        all_present = len(missing) == 0
        all_completed = all_present and len(incomplete) == 0
        return {
            "categories": categories,
            "required": required,
            "missing_categories": missing,
            "incomplete_categories": incomplete,
            "all_required_present": all_present,
            "all_required_completed": all_completed,
            "resources_configured": total_resources > 0,
            "total_resources": total_resources,
            "quiz_blocked_reason": (
                "Missing required categories: " + ", ".join(missing)
                if missing else (
                    "Incomplete categories: " + ", ".join(incomplete)
                    if incomplete else ""
                )
            ),
        }
    finally:
        conn.close()


def get_topics_with_incomplete_resource_config(course_id: int) -> list:
    """Return topics missing any required resource category (teacher/admin view)."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT t.id, t.title, ch.title
            FROM course_topics t
            JOIN course_chapters ch ON ch.id = t.chapter_id
            WHERE ch.course_id = ? AND ch.is_active = 1 AND t.is_active = 1
            ORDER BY ch.position, t.position
        """, (course_id,))
        topics = cursor.fetchall()
        result = []
        for topic_id, topic_title, chapter_title in topics:
            rows = cursor.execute("""
                SELECT r.category, COUNT(r.id)
                FROM topic_resources r
                WHERE r.topic_id = ?
                GROUP BY r.category
            """, (topic_id,)).fetchall()
            categories = {row[0]: row[1] for row in rows}
            required = ["notes", "videos", "examples", "exercises"]
            missing = [cat for cat in required if cat not in categories or categories[cat] == 0]
            if missing:
                result.append({
                    "topic_id": topic_id,
                    "topic_title": topic_title,
                    "chapter_title": chapter_title,
                    "missing_categories": missing,
                })
        return result
    finally:
        conn.close()


def _record_topic_mastery_completion(
    cursor, student_id: int, course_id: int, topic_id: int,
    percentage: float, mastery_pct: float,
) -> bool:
    """Shared Phase 1 mastery write-path used by topic quizzes and
    remedial retests. Runs inside the caller's transaction.

    When percentage >= mastery_pct: marks the topic completed in
    topic_progress (sticky — never revoked by later failures), awards
    +25 XP only on first completion, and recomputes enrollment progress.
    Returns True when the score met the mastery threshold.
    """
    if percentage < mastery_pct:
        return False
    cursor.execute("""
        SELECT completed, completed_at FROM topic_progress
        WHERE student_id = ? AND topic_id = ?
    """, (student_id, topic_id))
    previous_progress = cursor.fetchone()
    already_completed = bool(
        previous_progress
        and (previous_progress[0] or previous_progress[1])
    )
    if not already_completed:
        cursor.execute("""
            INSERT INTO topic_progress (
                student_id, topic_id, completed, completed_at
            ) VALUES (?, ?, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(student_id, topic_id) DO UPDATE SET
                completed = 1,
                completed_at = COALESCE(
                    topic_progress.completed_at, CURRENT_TIMESTAMP
                )
        """, (student_id, topic_id))
        cursor.execute(
            "UPDATE students SET xp_points = xp_points + 25 WHERE id = ?",
            (student_id,),
        )
    cursor.execute(
        "SELECT completed_modules FROM enrollments "
        "WHERE student_id = ? AND course_id = ?",
        (student_id, course_id),
    )
    enrollment_row = cursor.fetchone()
    if enrollment_row:
        completed_module_ids, _ = _read_module_progress(
            enrollment_row[0])
        cursor.execute(
            "SELECT modules_json FROM courses WHERE id = ?",
            (course_id,),
        )
        course_modules = json.loads(
            cursor.fetchone()[0] or "[]")
        new_pct = _calculate_course_progress(
            cursor, student_id, course_id, course_modules,
            completed_module_ids)
        cursor.execute("""
            UPDATE enrollments
            SET progress_pct = ?, last_accessed = CURRENT_TIMESTAMP
            WHERE student_id = ? AND course_id = ?
        """, (new_pct, student_id, course_id))
    return True


def get_course_outline(
    course_id: int,
    student_id: int | None = None,
    teacher_id: int | None = None,
):
    """Return course content only to an enrolled student or authorized teacher."""
    if (student_id is None) == (teacher_id is None):
        raise ValueError("Supply exactly one student or teacher identity.")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        if student_id is not None:
            cursor.execute("""
                SELECT 1
                FROM enrollments e
                JOIN courses c ON c.id = e.course_id
                WHERE e.student_id = ? AND e.course_id = ?
                  AND c.is_active = 1 AND c.publication_status = 'published'
            """, (student_id, course_id))
            if not cursor.fetchone():
                raise PermissionError("This course is unavailable to the student.")
        else:
            cursor.execute("""
                SELECT course_type, program_code FROM courses
                WHERE id = ?
            """, (course_id,))
            course = cursor.fetchone()
            if not course:
                raise PermissionError("The teacher cannot manage this course.")
            _assert_teacher_can_manage_course(cursor, teacher_id, course[1], course_id)

        cursor.execute("""
            SELECT ch.id, ch.title, ch.description, ch.learning_objectives,
                   ch.position, ch.is_active
            FROM course_chapters ch
            WHERE ch.course_id = ? AND (? = 1 OR ch.is_active = 1)
            ORDER BY ch.position, ch.id
        """, (course_id, int(teacher_id is not None)))
        chapters = cursor.fetchall()
        result = []
        is_first_topic = True
        prev_topic_completed = True
        # Preload chapter topics in one query.
        chapter_ids = [ch[0] for ch in chapters]
        topics_by_chapter = {cid: [] for cid in chapter_ids}
        if chapter_ids:
            placeholders = ",".join("?" for _ in chapter_ids)
            cursor.execute(f"""
                SELECT t.chapter_id, t.id, t.title, t.description, t.learning_objectives,
                       t.notes, t.important_concepts, t.position, t.is_active
                FROM course_topics t
                WHERE t.chapter_id IN ({placeholders}) AND (? = 1 OR t.is_active = 1)
                ORDER BY t.chapter_id, t.position, t.id
            """, (*chapter_ids, int(teacher_id is not None)))
            for row in cursor.fetchall():
                topics_by_chapter.setdefault(row[0], []).append(row[1:])
        all_topic_ids = [t[0] for cid in chapter_ids for t in topics_by_chapter.get(cid, [])]
        # Enrollment id once.
        enrollment_id = None
        if student_id is not None:
            erow = cursor.execute(
                "SELECT id FROM enrollments WHERE student_id = ? AND course_id = ?",
                (student_id, course_id),
            ).fetchone()
            enrollment_id = erow[0] if erow else None
        # Bulk resources.
        resources_by_topic = {tid: [] for tid in all_topic_ids}
        if all_topic_ids:
            ph = ",".join("?" for _ in all_topic_ids)
            try:
                cursor.execute(f"""
                    SELECT id, topic_id, resource_type, title, url, original_filename, mime_type, content, category
                    FROM topic_resources WHERE topic_id IN ({ph}) ORDER BY topic_id, id
                """, tuple(all_topic_ids))
                for item in cursor.fetchall():
                    resources_by_topic.setdefault(item[1], []).append(item)
            except sqlite3.OperationalError:
                cursor.execute(f"""
                    SELECT id, topic_id, resource_type, title, url, original_filename, mime_type, content, NULL AS category
                    FROM topic_resources WHERE topic_id IN ({ph}) ORDER BY topic_id, id
                """, tuple(all_topic_ids))
                for item in cursor.fetchall():
                    resources_by_topic.setdefault(item[1], []).append(item)
        # Bulk topic progress.
        progress_by_topic = {}
        if student_id is not None and all_topic_ids:
            ph = ",".join("?" for _ in all_topic_ids)
            cursor.execute(f"""
                SELECT topic_id, completed FROM topic_progress
                WHERE student_id = ? AND topic_id IN ({ph})
            """, (student_id, *all_topic_ids))
            progress_by_topic = {r[0]: bool(r[1]) for r in cursor.fetchall()}
        # Bulk resource completion.
        completed_resource_ids = set()
        if student_id is not None and enrollment_id and all_topic_ids:
            ph = ",".join("?" for _ in all_topic_ids)
            try:
                cursor.execute(f"""
                    SELECT rp.resource_id
                    FROM topic_resource_progress rp
                    WHERE rp.student_id = ? AND rp.enrollment_id = ? AND rp.completed = 1
                      AND rp.resource_id IN (
                          SELECT id FROM topic_resources WHERE topic_id IN ({ph})
                      )
                """, (student_id, enrollment_id, *all_topic_ids))
                completed_resource_ids = {row[0] for row in cursor.fetchall()}
            except sqlite3.OperationalError:
                completed_resource_ids = set()
        # Bulk quizzes.
        quiz_by_topic = {}
        if all_topic_ids:
            ph = ",".join("?" for _ in all_topic_ids)
            cursor.execute(f"""
                SELECT topic_id, id, title, passing_pct, time_limit_minutes, is_active
                FROM topic_quizzes WHERE topic_id IN ({ph})
            """, tuple(all_topic_ids))
            for row in cursor.fetchall():
                quiz_by_topic[row[0]] = row[1:]
        for chapter in chapters:
            topics = topics_by_chapter.get(chapter[0], [])
            topic_records = []
            for topic in topics:
                resource_rows = resources_by_topic.get(topic[0], [])
                resources = [{
                    "id": item[0], "type": item[2], "title": item[3], "url": item[4],
                    "filename": item[5], "mime_type": item[6],
                    "content": item[7],
                    "category": item[8],
                    "content_text": (
                        (item[7].decode("utf-8", errors="replace")
                         if isinstance(item[7], (bytes, bytearray)) else item[7])
                        if item[2] == "reading" and item[7] else None
                    ),
                } for item in resource_rows]
                resource_total_count = len(resources)
                resource_completed_count = 0
                if student_id is not None:
                    for resource in resources:
                        resource["completed"] = resource["id"] in completed_resource_ids
                        if resource["completed"]:
                            resource_completed_count += 1
                quiz = quiz_by_topic.get(topic[0])
                if student_id is not None and (not quiz or not quiz[4]):
                    quiz = None
                topic_completed = bool(progress_by_topic.get(topic[0], False))
                # Sequential rule: the first active topic is unlocked; every
                # later topic unlocks only when its predecessor is completed.
                unlocked = is_first_topic or prev_topic_completed
                locked = (
                    student_id is not None
                    and not topic_completed
                    and not unlocked
                )
                is_first_topic = False
                prev_topic_completed = topic_completed
                if locked:
                    # Locked topics expose only syllabus metadata — notes,
                    # concepts, resources and the quiz stay server-side.
                    topic_records.append({
                        "id": topic[0], "title": topic[1],
                        "description": topic[2],
                        "learning_objectives": topic[3], "notes": "",
                        "important_concepts": "", "position": topic[6],
                        "is_active": bool(topic[7]),
                        "resources": [], "quiz": None,
                        "completed": False, "locked": True,
                        "status": "locked",
                        "resource_total_count": 0,
                        "resource_completed_count": 0,
                    })
                    continue
                if topic_completed:
                    topic_status = "passed"
                elif quiz:
                    # Align outline status with authoritative server-side gating.
                    if enrollment_id and are_all_topic_resources_completed(
                        student_id, enrollment_id, topic[0], cursor=cursor
                    ):
                        topic_status = "quiz_pending"
                    else:
                        topic_status = "available"
                else:
                    topic_status = "available"
                topic_records.append({
                    "id": topic[0], "title": topic[1], "description": topic[2],
                    "learning_objectives": topic[3], "notes": topic[4],
                    "important_concepts": topic[5], "position": topic[6],
                    "is_active": bool(topic[7]),
                    "resources": resources,
                    "quiz": None if not quiz else {
                        "id": quiz[0], "title": quiz[1], "passing_pct": quiz[2],
                        "time_limit_minutes": quiz[3],
                    },
                    "completed": topic_completed, "locked": False,
                    "status": topic_status,
                    "resource_total_count": resource_total_count,
                    "resource_completed_count": resource_completed_count,
                })
            result.append({
                "id": chapter[0], "title": chapter[1], "description": chapter[2],
                "learning_objectives": chapter[3], "position": chapter[4],
                "is_active": bool(chapter[5]),
                "topics": topic_records,
            })
        return result
    finally:
        conn.close()


def set_topic_completion(student_id: int, topic_id: int, completed: bool) -> int:
    if not isinstance(completed, bool):
        raise ValueError("Topic completion must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT ch.course_id, c.is_active, c.publication_status, c.modules_json
            FROM course_topics t JOIN course_chapters ch ON ch.id = t.chapter_id
            JOIN courses c ON c.id = ch.course_id
            WHERE t.id = ? AND t.is_active = 1 AND ch.is_active = 1
        """, (topic_id,))
        row = cursor.fetchone()
        if not row:
            raise ValueError("This topic is unavailable.")
        course_id = row[0]
        if not row[1] or row[2] != "published":
            raise PermissionError("This course is unavailable to the student.")
        cursor.execute(
            "SELECT completed_modules FROM enrollments "
            "WHERE student_id = ? AND course_id = ?",
            (student_id, course_id),
        )
        enrollment = cursor.fetchone()
        if not enrollment:
            raise PermissionError("Enroll in this course before recording progress.")
        if _topic_has_active_quiz(cursor, topic_id):
            raise ValueError(
                "This topic is completed by passing its quiz; "
                "manual completion is not available."
            )
        if completed and not _topic_is_unlocked(
            cursor, student_id, course_id, topic_id
        ):
            raise PermissionError(
                "Complete the previous topic in the syllabus before this one."
            )
        completed_module_ids, _ = _read_module_progress(enrollment[0])
        cursor.execute("""
            SELECT completed, completed_at FROM topic_progress
            WHERE student_id = ? AND topic_id = ?
        """, (student_id, topic_id))
        previous = cursor.fetchone()
        was_ever_completed = bool(previous and (previous[0] or previous[1]))
        newly_completed = completed and not was_ever_completed
        cursor.execute("""
            INSERT INTO topic_progress (student_id, topic_id, completed, completed_at)
            VALUES (?, ?, ?, CASE WHEN ? = 1 THEN CURRENT_TIMESTAMP ELSE NULL END)
            ON CONFLICT(student_id, topic_id) DO UPDATE SET
                completed = excluded.completed,
                completed_at = CASE
                    WHEN topic_progress.completed_at IS NOT NULL
                        THEN topic_progress.completed_at
                    WHEN topic_progress.completed = 1 OR excluded.completed = 1
                        THEN CURRENT_TIMESTAMP
                    ELSE NULL
                END
        """, (student_id, topic_id, int(completed), int(completed)))
        modules = json.loads(row[3] or "[]")
        progress_pct = _calculate_course_progress(
            cursor, student_id, course_id, modules, completed_module_ids
        )
        cursor.execute("""
            UPDATE enrollments
            SET progress_pct = ?, last_accessed = CURRENT_TIMESTAMP
            WHERE student_id = ? AND course_id = ?
        """, (progress_pct, student_id, course_id))
        if newly_completed:
            cursor.execute(
                "UPDATE students SET xp_points = xp_points + 25 WHERE id = ?",
                (student_id,),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if completed:
        issue_course_certificate(student_id, course_id)
    return progress_pct


def save_topic_quiz(
    teacher_id: int,
    topic_id: int,
    title: str,
    questions: list[dict],
    passing_pct: int = 70,
    time_limit_minutes: int | None = None,
) -> int:
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Quiz title is required.")
    _validate_percentage(passing_pct, "quiz passing")
    if time_limit_minutes is not None and (
        type(time_limit_minutes) is not int or time_limit_minutes < 1
    ):
        raise ValueError("Time limit must be a positive number of minutes.")
    if not isinstance(questions, list) or not questions:
        raise ValueError("Add at least one quiz question.")
    normalized = []
    for question in questions:
        prompt = str(question.get("prompt", "")).strip()
        options = question.get("options")
        if isinstance(options, dict):
            options = [{"id": str(key), "text": str(value).strip()} for key, value in options.items()]
        if not isinstance(options, list) or len(options) < 2:
            raise ValueError("Each question needs at least two answer options.")
        clean_options = []
        option_ids = set()
        for option in options:
            if isinstance(option, dict):
                option_id = str(option.get("id", "")).strip()
                option_text = str(option.get("text", "")).strip()
            else:
                option_id = str(len(clean_options) + 1)
                option_text = str(option).strip()
            if not option_id or not option_text or option_id in option_ids:
                raise ValueError("Quiz options require unique IDs and non-empty text.")
            option_ids.add(option_id)
            clean_options.append({"id": option_id, "text": option_text})
        correct = str(question.get("correct_answer", "")).strip()
        marks = question.get("marks", 1)
        if not prompt or correct not in option_ids or type(marks) is not int or marks < 1:
            raise ValueError("Each quiz question needs a prompt, valid answer, and positive marks.")
        normalized.append((
            prompt, json.dumps(clean_options, ensure_ascii=False), correct,
            str(question.get("explanation", "")).strip(), marks,
        ))

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_owns_topic(cursor, teacher_id, topic_id)
        cursor.execute(
            "SELECT id FROM topic_quizzes WHERE topic_id = ?",
            (topic_id,),
        )
        row = cursor.fetchone()
        if row:
            quiz_id = row[0]
            cursor.execute("""
                UPDATE topic_quizzes
                SET title = ?, passing_pct = ?, time_limit_minutes = ?,
                    is_active = 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (clean_title, passing_pct, time_limit_minutes, quiz_id))
            cursor.execute(
                "DELETE FROM topic_quiz_questions WHERE quiz_id = ?",
                (quiz_id,),
            )
        else:
            cursor.execute("""
                INSERT INTO topic_quizzes (topic_id, title, passing_pct, time_limit_minutes)
                VALUES (?, ?, ?, ?)
            """, (topic_id, clean_title, passing_pct, time_limit_minutes))
            quiz_id = cursor.lastrowid
        cursor.executemany("""
            INSERT INTO topic_quiz_questions (
                quiz_id, prompt, options_json, correct_answer, explanation, marks, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [
            (quiz_id, *question, position)
            for position, question in enumerate(normalized)
        ])
        conn.commit()
        return quiz_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_topic_quiz_for_student(student_id: int, quiz_id: int) -> dict:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT q.topic_id, q.title, q.passing_pct, q.time_limit_minutes,
                   ch.course_id, c.publication_status, c.is_active
            FROM topic_quizzes q
            JOIN course_topics t ON t.id = q.topic_id
            JOIN course_chapters ch ON ch.id = t.chapter_id
            JOIN courses c ON c.id = ch.course_id
            JOIN enrollments e ON e.course_id = c.id AND e.student_id = ?
            WHERE q.id = ? AND q.is_active = 1 AND t.is_active = 1 AND ch.is_active = 1
              AND c.is_active = 1 AND c.publication_status = 'published'
        """, (student_id, quiz_id))
        quiz = cursor.fetchone()
        if not quiz:
            raise PermissionError("This quiz is unavailable to the student.")
        if not _topic_is_unlocked(cursor, student_id, quiz[4], quiz[0]):
            raise PermissionError(
                "Complete the previous topic and pass its quiz to unlock this topic."
            )
        # Server-side quiz gating: all required resources must be completed
        # before the quiz is opened/rendered.
        enrollment_row = cursor.execute("""
            SELECT id FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, quiz[4])).fetchone()
        if not enrollment_row:
            raise PermissionError("Not enrolled in this course.")
        if not are_all_topic_resources_completed(student_id, enrollment_row[0], quiz[0]):
            raise PermissionError(
                "Complete all required learning resources before starting this quiz."
            )
        cursor.execute("""
            SELECT id, prompt, options_json, marks, position
            FROM topic_quiz_questions WHERE quiz_id = ? ORDER BY position, id
        """, (quiz_id,))
        questions = cursor.fetchall()
        return {
            "id": quiz_id, "topic_id": quiz[0], "title": quiz[1],
            "passing_pct": quiz[2], "time_limit_minutes": quiz[3],
            "questions": [{
                "id": row[0], "prompt": row[1],
                "options": json.loads(row[2]), "marks": row[3],
            } for row in questions],
        }
    finally:
        conn.close()


def submit_topic_quiz_attempt(student_id: int, quiz_id: int, answers: dict) -> dict:
    if not isinstance(answers, dict):
        raise ValueError("Quiz answers must be submitted as a question-to-answer map.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT q.topic_id, q.passing_pct, ch.course_id, q.title
            FROM topic_quizzes q
            JOIN course_topics t ON t.id = q.topic_id AND t.is_active = 1
            JOIN course_chapters ch ON ch.id = t.chapter_id AND ch.is_active = 1
            JOIN courses c ON c.id = ch.course_id
            JOIN enrollments e ON e.course_id = ch.course_id AND e.student_id = ?
            WHERE q.id = ? AND q.is_active = 1
              AND c.is_active = 1 AND c.publication_status = 'published'
        """, (student_id, quiz_id))
        quiz = cursor.fetchone()
        if not quiz:
            raise PermissionError("This quiz is unavailable to the student.")
        if not _topic_is_unlocked(cursor, student_id, quiz[2], quiz[0]):
            raise PermissionError(
                "Complete the previous topic and pass its quiz to unlock this topic."
            )
        # Server-side quiz gating: all required resources must be completed
        # before the Learning Quiz can be submitted.
        enrollment_row = cursor.execute("""
            SELECT id FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, quiz[2])).fetchone()
        if not enrollment_row:
            conn.rollback()
            raise PermissionError("Not enrolled in this course.")
        enrollment_id = enrollment_row[0]
        if not are_all_topic_resources_completed(student_id, enrollment_id, quiz[0]):
            conn.rollback()
            raise PermissionError(
                "Complete all required learning resources before submitting this quiz."
            )
        cursor.execute("""
            SELECT id, options_json, correct_answer, marks, explanation
            FROM topic_quiz_questions WHERE quiz_id = ? ORDER BY position, id
        """, (quiz_id,))
        questions = cursor.fetchall()
        if not questions:
            raise ValueError("This quiz has no questions.")
        normalized_answers = {}
        score = 0
        total = 0
        feedback = []
        for row in questions:
            question_id, options_json, correct, marks, explanation = row
            options = json.loads(options_json)
            selected = str(answers.get(str(question_id), answers.get(question_id, "")))
            allowed = {option["id"] for option in options}
            if not selected:
                raise ValueError("Answer every question before submitting this quiz.")
            if selected not in allowed:
                raise ValueError("An answer contains an unknown option.")
            normalized_answers[str(question_id)] = selected
            is_correct = selected == correct
            total += marks
            score += marks if is_correct else 0
            feedback.append({
                "question_id": question_id, "correct": is_correct,
                "correct_answer": correct, "explanation": explanation,
            })
        percentage = round(score * 100 / total, 1)
        mastery_pct = _topic_mastery_threshold(quiz[1])
        passed = percentage >= mastery_pct
        cursor.execute("""
            INSERT INTO topic_quiz_attempts (
                quiz_id, student_id, answers_json, score, total_marks, percentage, passed
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            quiz_id, student_id, json.dumps(normalized_answers),
            score, total, percentage, int(passed),
        ))
        attempt_id = cursor.lastrowid

        # Quiz-linked completion: a mastery-level pass (>= 80%, or the
        # teacher's stricter passing_pct) completes the topic in
        # topic_progress. Completion is sticky — later failed retakes do
        # not revoke it, and XP is awarded only on first completion.
        topic_completed = _record_topic_mastery_completion(
            cursor, student_id, quiz[2], quiz[0], percentage, mastery_pct)
        remedial_eligible = False
        if not passed and not topic_completed:
            _, ev_seen, ev_missed = _remedial_evidence(
                cursor, student_id, quiz[0]
            )
            ev_acc = round((ev_seen - ev_missed) * 100 / ev_seen, 1) if ev_seen else 0.0
            remedial_eligible = (
                ev_missed >= _REMEDIAL_MIN_MISSES
                and ev_acc < _REMEDIAL_MAX_ACCURACY
            )
        conn.commit()
        remedial_plan_id = None
        if remedial_eligible:
            try:
                remedial_plan = get_or_create_remedial_plan(
                    student_id, quiz[0]
                )
                remedial_plan_id = remedial_plan["id"]
            except (PermissionError, ValueError, sqlite3.Error):
                # The quiz attempt remains saved and authoritative. A plan
                # should never be fabricated or replace quiz history.
                remedial_plan_id = None
        result = {
            "attempt_id": attempt_id, "score": score, "total_marks": total,
            "percentage": percentage, "passed": passed, "feedback": feedback,
            "topic_completed": topic_completed,
            "mastery_pct": mastery_pct,
            "remedial_eligible": remedial_eligible,
            "remedial_plan_id": remedial_plan_id,
        }
        course_id = quiz[2]
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    quiz_title = quiz[3] if quiz and len(quiz) > 3 else "Topic quiz"
    outcome = "passed" if passed else "did not pass"
    try:
        dispatch_student_learning_event(
            student_id, "quiz_result",
            f"Quiz result: {quiz_title}",
            f"Scored {score}/{total} ({percentage}%) — {outcome}.",
            send_email=True,
            event_key=f"topic_quiz_attempt:{attempt_id}")
    except Exception:
        pass
    if result.get("topic_completed"):
        try:
            topic_label = quiz_title
            try:
                conn2 = get_connection()
                row = conn2.execute("SELECT title FROM course_topics WHERE id=?", (quiz[0],)).fetchone()
                conn2.close()
                if row and row[0]:
                    topic_label = row[0]
            except Exception:
                pass
            dispatch_student_learning_event(
                student_id, "topic_completed",
                f"Topic completed: {topic_label}",
                f"You completed {topic_label} by scoring {percentage}% ({score}/{total}).",
                send_email=False,
            )
        except Exception:
            pass
    if passed:
        issue_course_certificate(student_id, course_id)
    return result


def set_topic_quiz_active(teacher_id: int, topic_id: int, is_active: bool) -> None:
    if not isinstance(is_active, bool):
        raise ValueError("Quiz active status must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_owns_topic(cursor, teacher_id, topic_id)
        cursor.execute("""
            UPDATE topic_quizzes
            SET is_active = ?, updated_at = CURRENT_TIMESTAMP
            WHERE topic_id = ?
        """, (int(is_active), topic_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_topic_quiz_for_teacher(teacher_id: int, topic_id: int):
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _assert_teacher_owns_topic(cursor, teacher_id, topic_id)
        cursor.execute("""
            SELECT id, title, passing_pct, time_limit_minutes, is_active
            FROM topic_quizzes WHERE topic_id = ?
        """, (topic_id,))
        quiz = cursor.fetchone()
        if not quiz:
            return None
        cursor.execute("""
            SELECT prompt, options_json, correct_answer, explanation, marks
            FROM topic_quiz_questions WHERE quiz_id = ? ORDER BY position, id
        """, (quiz[0],))
        return {
            "id": quiz[0], "title": quiz[1], "passing_pct": quiz[2],
            "time_limit_minutes": quiz[3], "is_active": bool(quiz[4]),
            "questions": [{
                "prompt": row[0], "options": json.loads(row[1]),
                "correct_answer": row[2], "explanation": row[3], "marks": row[4],
            } for row in cursor.fetchall()],
        }
    finally:
        conn.close()


def get_student_topic_analytics(student_id: int):
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT c.id, c.title, ch.id, ch.title, topic.id, topic.title,
                   COALESCE(progress.completed, 0), q.id, q.title,
                   attempt.percentage, attempt.passed, attempt.attempted_at
            FROM enrollments e
            JOIN courses c ON c.id = e.course_id
            JOIN course_chapters ch ON ch.course_id = c.id AND ch.is_active = 1
            JOIN course_topics topic ON topic.chapter_id = ch.id AND topic.is_active = 1
            LEFT JOIN topic_progress progress
              ON progress.topic_id = topic.id AND progress.student_id = e.student_id
            LEFT JOIN topic_quizzes q ON q.topic_id = topic.id AND q.is_active = 1
            LEFT JOIN topic_quiz_attempts attempt ON attempt.id = (
                SELECT MAX(a.id) FROM topic_quiz_attempts a
                WHERE a.quiz_id = q.id AND a.student_id = e.student_id
            )
            WHERE e.student_id = ?
            ORDER BY c.id, ch.position, topic.position
        """, (student_id,)).fetchall()
        return [{
            "course_id": row[0], "course_title": row[1],
            "chapter_id": row[2], "chapter_title": row[3],
            "topic_id": row[4], "topic_title": row[5],
            "completed": bool(row[6]), "quiz_id": row[7],
            "quiz_title": row[8], "latest_percentage": row[9],
            "passed": bool(row[10]) if row[10] is not None else None,
            "attempted_at": row[11],
            "weak_topic": row[9] is not None and row[9] < 70,
        } for row in rows]
    finally:
        conn.close()


def get_teacher_course_progress(teacher_id: int, course_id: int | None = None):
    accessible_courses = get_teacher_courses(teacher_id)
    accessible_ids = [item["id"] for item in accessible_courses]
    if course_id is not None and course_id not in accessible_ids:
        raise PermissionError("The teacher cannot view this course's progress.")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        ids = accessible_ids if course_id is None else [course_id]
        result = []
        for selected_course_id in ids:
            cursor.execute("""
                SELECT course_type, program_code, modules_json FROM courses WHERE id = ?
            """, (selected_course_id,))
            course = cursor.fetchone()
            if not course:
                raise PermissionError("The teacher cannot view this course's progress.")
            _assert_teacher_can_manage_course(
                cursor, teacher_id, course[1], selected_course_id
            )
            course_modules = json.loads(course[2] or "[]")
            cursor.execute("""
                SELECT s.id, s.name, s.email, e.completed_modules, e.last_accessed,
                       COUNT(DISTINCT CASE WHEN p.completed = 1 THEN p.topic_id END),
                       COUNT(DISTINCT topic.id),
                       COUNT(DISTINCT a.id),
                       AVG(attempt.percentage)
                FROM enrollments e
                JOIN students s ON s.id = e.student_id
                LEFT JOIN course_chapters ch
                  ON ch.course_id = e.course_id AND ch.is_active = 1
                LEFT JOIN course_topics topic
                  ON topic.chapter_id = ch.id AND topic.is_active = 1
                LEFT JOIN topic_progress p
                  ON p.topic_id = topic.id AND p.student_id = s.id
                LEFT JOIN topic_quizzes q
                  ON q.topic_id = topic.id AND q.is_active = 1
                LEFT JOIN topic_quiz_attempts attempt
                  ON attempt.quiz_id = q.id AND attempt.student_id = s.id
                LEFT JOIN assignments a
                  ON a.course_id = e.course_id
                WHERE e.course_id = ?
                GROUP BY s.id, e.course_id, e.completed_modules, e.last_accessed
                ORDER BY s.name COLLATE NOCASE
            """, (selected_course_id,))
            for row in cursor.fetchall():
                completed_ids, _ = _read_module_progress(row[3])
                computed_pct = _calculate_course_progress(
                    cursor, row[0], selected_course_id,
                    course_modules, completed_ids,
                )
                result.append({
                    "course_id": selected_course_id, "student_id": row[0],
                    "student_name": row[1], "student_email": row[2],
                    "progress_pct": computed_pct, "last_accessed": row[4],
                    "completed_topics": row[5], "total_topics": row[6],
                    "assignment_count": row[7],
                    "average_quiz_pct": round(row[8] or 0, 1),
                })
        return result
    finally:
        conn.close()


def get_teacher_leaderboard(teacher_id: int, limit: int = 15):
    if type(limit) is not int or limit < 1:
        raise ValueError("Leaderboard limit must be a positive whole number.")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        scoped = cursor.execute("""
            SELECT DISTINCT e.student_id, e.course_id
            FROM enrollments e
            JOIN courses c ON c.id = e.course_id
            WHERE (
                (
                    c.teacher_id = ?
                    AND (
                        c.course_type != 'academic'
                        OR EXISTS (
                            SELECT 1 FROM teacher_program_permissions p
                            WHERE p.teacher_id = ? AND p.program_code = c.program_code
                        )
                    )
                )
                OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = c.id
                )
            )
        """, (teacher_id, teacher_id, teacher_id)).fetchall()
        course_ids = sorted({course_id for _, course_id in scoped})
        progress_by_student = {}
        for student_id, _, pct in _iter_enrollment_progress(
            cursor, course_ids=course_ids
        ):
            progress_by_student.setdefault(student_id, []).append(pct)
        student_progress = {
            student_id: sum(values) / len(values)
            for student_id, values in progress_by_student.items()
        }
        if not student_progress:
            return []
        course_ph = ",".join("?" for _ in course_ids)
        student_ph = ",".join("?" for _ in student_progress)
        cursor.execute(f"""
            SELECT e.student_id, AVG(attempt.percentage) AS quiz_average
            FROM enrollments e
            JOIN course_chapters ch ON ch.course_id = e.course_id AND ch.is_active = 1
            JOIN course_topics topic ON topic.chapter_id = ch.id AND topic.is_active = 1
            JOIN topic_quizzes q ON q.topic_id = topic.id AND q.is_active = 1
            JOIN topic_quiz_attempts attempt
              ON attempt.quiz_id = q.id AND attempt.student_id = e.student_id
            WHERE e.course_id IN ({course_ph})
              AND e.student_id IN ({student_ph})
            GROUP BY e.student_id
        """, course_ids + list(student_progress))
        quiz_averages = {
            row[0]: row[1] for row in cursor.fetchall()
        }
        cursor.execute(f"""
            SELECT id, name, avatar FROM students
            WHERE id IN ({student_ph})
        """, list(student_progress))
        student_rows = {row[0]: row for row in cursor.fetchall()}
        ranked = sorted(
            student_progress.items(),
            key=lambda item: (-item[1], item[0]),
        )
        return [{
            "rank": rank,
            "student_id": student_id,
            "name": student_rows[student_id][1],
            "avatar": student_rows[student_id][2] or "🎓",
            "course_progress_pct": round(progress_pct, 1),
            "quiz_average_pct": round(quiz_averages.get(student_id) or 0, 1),
        } for rank, (student_id, progress_pct) in enumerate(ranked[:limit], 1)]
    finally:
        conn.close()


def get_student_topic_quiz_history(student_id: int):
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT c.title, ch.title, topic.title, q.title, a.score, a.total_marks,
                   a.percentage, a.passed, a.attempted_at
            FROM topic_quiz_attempts a
            JOIN topic_quizzes q ON q.id = a.quiz_id
            JOIN course_topics topic ON topic.id = q.topic_id
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            JOIN courses c ON c.id = ch.course_id
            WHERE a.student_id = ?
            ORDER BY a.id DESC
        """, (student_id,)).fetchall()
        return [{
            "course_title": row[0], "chapter_title": row[1],
            "topic_title": row[2], "quiz_title": row[3],
            "score": row[4], "total_marks": row[5],
            "percentage": row[6], "passed": bool(row[7]),
            "attempted_at": row[8],
        } for row in rows]
    finally:
        conn.close()


def get_student_topic_quiz_answer_details(student_id: int):
    """Return one student's stored topic-quiz answers with per-question detail.

    Read-only: reconstructs correctness by joining each attempt's
    answers_json ({question_id: option_id}) against the quiz's current
    topic_quiz_questions rows. Malformed JSON, unanswered questions and
    answers to since-deleted questions are tolerated and reported, never
    raised. Option IDs are resolved to their display text.
    """
    conn = get_connection()
    try:
        cursor = conn.cursor()
        rows = cursor.execute("""
            SELECT a.id, a.quiz_id, a.answers_json, a.percentage, a.passed,
                   a.attempted_at, q.topic_id, q.title, topic.title,
                   ch.title, c.id, c.title
            FROM topic_quiz_attempts a
            JOIN topic_quizzes q ON q.id = a.quiz_id
            JOIN course_topics topic ON topic.id = q.topic_id
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            JOIN courses c ON c.id = ch.course_id
            WHERE a.student_id = ?
            ORDER BY a.id
        """, (student_id,)).fetchall()
        if not rows:
            return []

        quiz_ids = sorted({row[1] for row in rows})
        questions_by_quiz = {}
        if quiz_ids:
            placeholders = ",".join("?" for _ in quiz_ids)
            cursor.execute(f"""
                SELECT id, prompt, options_json, correct_answer,
                       explanation, marks, quiz_id
                FROM topic_quiz_questions
                WHERE quiz_id IN ({placeholders})
            """, quiz_ids)
            for q in cursor.fetchall():
                questions_by_quiz.setdefault(q[6], []).append(q[:6])

        attempts = []
        for row in rows:
            (attempt_id, quiz_id, answers_raw, percentage, passed,
             attempted_at, topic_id, quiz_title, topic_title,
             chapter_title, course_id, course_title) = row
            try:
                answers = json.loads(answers_raw or "{}")
                answers_valid = isinstance(answers, dict)
            except (TypeError, ValueError):
                answers, answers_valid = {}, False
            if not answers_valid:
                answers = {}

            questions = []
            unmatched = 0
            known_ids = set()
            for q in questions_by_quiz.get(quiz_id, []):
                qid, prompt, options_raw, correct, expl, marks = q
                qid_key = str(qid)
                known_ids.add(qid_key)
                try:
                    options = json.loads(options_raw or "[]")
                except (TypeError, ValueError):
                    options = []
                option_text = {
                    str(o.get("id")): str(o.get("text", ""))
                    for o in options if isinstance(o, dict)
                }
                selected = answers.get(qid_key)
                selected = "" if selected is None else str(selected)
                questions.append({
                    "question_id": qid,
                    "prompt": prompt,
                    "selected_option_id": selected,
                    "selected_text": option_text.get(selected, ""),
                    "correct_answer_id": correct,
                    "correct_text": option_text.get(str(correct), ""),
                    "answered": bool(selected),
                    "is_correct": bool(selected) and selected == str(correct),
                    "marks": marks,
                    "explanation": expl,
                })
            for key in answers:
                if str(key) not in known_ids:
                    unmatched += 1
            attempts.append({
                "attempt_id": attempt_id,
                "quiz_id": quiz_id,
                "quiz_title": quiz_title,
                "topic_id": topic_id,
                "topic_title": topic_title,
                "chapter_title": chapter_title,
                "course_id": course_id,
                "course_title": course_title,
                "percentage": percentage,
                "passed": bool(passed),
                "attempted_at": attempted_at,
                "questions": questions,
                "unmatched_answers": unmatched,
                "answers_valid": answers_valid,
            })
        return attempts
    finally:
        conn.close()


# ------------------------------------------------------------------
# Remedial learning roadmap (Phase 2b R1)
# ------------------------------------------------------------------

_REMEDIAL_MIN_MISSES = 2
_REMEDIAL_MAX_ACCURACY = 80.0


def _remedial_topic_context(cursor, student_id, topic_id):
    """Verify the student may study this topic and return its context.

    Enforces: topic/chapter/course active, course published, student
    enrolled, and the topic unlocked per Phase 1 sequential rules.
    """
    row = cursor.execute("""
        SELECT t.id, t.title, t.notes, t.important_concepts,
               ch.title, ch.course_id, c.title, c.publication_status,
               c.is_active
        FROM course_topics t
        JOIN course_chapters ch ON ch.id = t.chapter_id
        JOIN courses c ON c.id = ch.course_id
        JOIN enrollments e ON e.course_id = c.id AND e.student_id = ?
        WHERE t.id = ? AND t.is_active = 1 AND ch.is_active = 1
    """, (student_id, topic_id)).fetchone()
    if not row:
        raise PermissionError("This topic is not available for remedial learning.")
    (tid, topic_title, notes, concepts, chapter_title, course_id,
     course_title, pub_status, course_active) = row
    if not course_active or pub_status != "published":
        raise PermissionError("This course is not currently available.")
    if not _topic_is_unlocked(cursor, student_id, course_id, tid):
        raise PermissionError(
            "Complete the previous topic and pass its quiz to unlock this topic."
        )
    return {
        "topic_id": tid, "topic_title": topic_title, "notes": notes or "",
        "important_concepts": concepts or "", "chapter_title": chapter_title,
        "course_id": course_id, "course_title": course_title,
    }


def _remedial_topic_resources(cursor, topic_id):
    rows = cursor.execute("""
        SELECT resource_type, title, url
        FROM topic_resources WHERE topic_id = ? ORDER BY id
    """, (topic_id,)).fetchall()
    return [
        {"type": r[0], "title": r[1], "url": r[2]}
        for r in rows if r[2]  # only resources with a reachable URL
    ]


def _remedial_evidence(cursor, student_id, topic_id):
    """Collect missed-question evidence for one topic across attempts.

    Returns (evidence_list, seen, missed). evidence_list holds one entry
    per distinct missed question (latest attempt wins), enriched with the
    question's current options so it can serve as an understanding check.
    """
    rows = cursor.execute("""
        SELECT a.id, a.quiz_id, a.answers_json
        FROM topic_quiz_attempts a
        JOIN topic_quizzes q ON q.id = a.quiz_id
        WHERE a.student_id = ? AND q.topic_id = ?
        ORDER BY a.id
    """, (student_id, topic_id)).fetchall()
    questions_by_quiz = {}
    missed = {}
    seen = missed_count = 0
    for attempt_id, quiz_id, answers_raw in rows:
        if quiz_id not in questions_by_quiz:
            questions_by_quiz[quiz_id] = cursor.execute("""
                SELECT id, prompt, options_json, correct_answer,
                       explanation, marks
                FROM topic_quiz_questions WHERE quiz_id = ?
            """, (quiz_id,)).fetchall()
        try:
            answers = json.loads(answers_raw or "{}")
        except (TypeError, ValueError):
            continue  # unparseable attempt contributes no evidence
        if not isinstance(answers, dict):
            continue
        for qid, prompt, options_raw, correct, expl, marks in \
                questions_by_quiz[quiz_id]:
            key = str(qid)
            seen += 1
            selected = str(answers.get(key, ""))
            if selected == str(correct):
                continue
            missed_count += 1
            try:
                options = json.loads(options_raw or "[]")
            except (TypeError, ValueError):
                options = []
            option_text = {
                str(o.get("id")): str(o.get("text", ""))
                for o in options if isinstance(o, dict)
            }
            missed[key] = {
                "question_id": qid,
                "prompt": prompt,
                "selected_text": option_text.get(selected, ""),
                "correct_text": option_text.get(str(correct), ""),
                "correct_answer_id": str(correct),
                "explanation": expl or "",
                "options": [
                    {"id": str(o.get("id")), "text": str(o.get("text", ""))}
                    for o in options if isinstance(o, dict)
                ],
                "attempt_id": attempt_id,
            }
    # Latest attempt's wording wins; keep deterministic order by question id.
    evidence = [missed[k] for k in sorted(missed, key=lambda x: int(x)
                                          if str(x).isdigit() else str(x))]
    return evidence, seen, missed_count


_REMEDIAL_CHECK_PATCHES = {
    # Defective Gemini-generated check (stored lesson content): options were
    # valid but rendered inline, and distractors were ambiguous. Replaced at
    # read time with an approved single-correct-answer MCQ — stored rows are
    # never modified, so historical data and the live DB stay untouched.
    "Which of the following code snippets correctly adheres to Python's comment syntax, identifier naming rules, and output functionality?": {
        "prompt": "Which Python snippet correctly uses a comment, a valid identifier, and prints the user id?",
        "options": [
            {"id": "A", "text": "# Set user details\n_user_id = 101\nprint(_user_id)"},
            {"id": "B", "text": "// Set user details\nuser_id = 101\nprint(user_id)"},
            {"id": "C", "text": "# Set user details\nuser-id = 101\nprint(user-id)"},
            {"id": "D", "text": "# Set user details\n_user_id = 101\ninput(_user_id)"},
        ],
        "correct_answer": "A",
        "explanation": (
            "A uses '#' for the comment, '_user_id' is a valid Python "
            "identifier, and print() outputs the value. B uses '//' which is "
            "not a Python comment. C uses hyphens inside the identifier, a "
            "syntax error. D calls input(), which waits for keyboard input "
            "instead of printing the value."
        ),
    },
}


def _patch_remedial_check(content):
    """Apply approved content corrections to a decoded lesson dict."""
    if not isinstance(content, dict):
        return content
    check = content.get("check")
    if not isinstance(check, dict):
        return content
    prompt = str(check.get("prompt") or "")
    patch = _REMEDIAL_CHECK_PATCHES.get(prompt)
    if patch and any("_user_id" in str(o.get("text", ""))
                     for o in check.get("options") or [] if isinstance(o, dict)):
        content = dict(content)
        content["check"] = dict(check)
        content["check"].update(patch)
    return content


def _plan_to_dict(row, lessons=None):
    return {
        "id": row[0], "student_id": row[1], "topic_id": row[2],
        "course_id": row[3], "status": row[4], "current_level": row[5],
        "cycle_count": row[6], "evidence": json.loads(row[7] or "[]"),
        "created_at": row[8], "updated_at": row[9],
        "lessons": lessons or [],
    }


def _fetch_plan(cursor, plan_id):
    return cursor.execute("""
        SELECT id, student_id, topic_id, course_id, status, current_level,
               cycle_count, evidence_json, created_at, updated_at
        FROM remedial_plans WHERE id = ?
    """, (plan_id,)).fetchone()


def _fetch_lessons(cursor, plan_id, cycle=None):
    if cycle is None:
        rows = cursor.execute("""
            SELECT id, level, cycle, title, content_json, source, created_at
            FROM remedial_lessons WHERE plan_id = ? ORDER BY level, cycle
        """, (plan_id,)).fetchall()
    else:
        rows = cursor.execute("""
            SELECT id, level, cycle, title, content_json, source, created_at
            FROM remedial_lessons WHERE plan_id = ? AND cycle = ?
            ORDER BY level, cycle
        """, (plan_id, int(cycle))).fetchall()
    lessons = []
    for rid, level, cycle, title, content_raw, source, created in rows:
        try:
            content = json.loads(content_raw or "{}")
        except (TypeError, ValueError):
            content = {}
        lessons.append({
            "id": rid, "level": level, "cycle": cycle, "title": title,
            "content": _patch_remedial_check(content),
            "source": source, "created_at": created,
        })
    return lessons


def get_student_remedial_plans(student_id: int):
    """List the student's remedial plans with topic/course titles."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        rows = cursor.execute("""
            SELECT p.id, p.student_id, p.topic_id, p.course_id, p.status,
                   p.current_level, p.cycle_count, p.evidence_json,
                   p.created_at, p.updated_at, t.title, c.title,
                   tp.completed,
                   EXISTS (
                       SELECT 1 FROM remedial_attempts a
                       JOIN remedial_quizzes rq ON rq.id = a.quiz_id
                       WHERE rq.plan_id = p.id
                         AND a.student_id = p.student_id
                         AND a.passed = 1
                   ) AS has_passed_retest
            FROM remedial_plans p
            JOIN course_topics t ON t.id = p.topic_id
            JOIN courses c ON c.id = p.course_id
            LEFT JOIN topic_progress tp
                ON tp.student_id = p.student_id AND tp.topic_id = p.topic_id
            WHERE p.student_id = ?
            ORDER BY p.updated_at DESC
        """, (student_id,)).fetchall()
        return [{
            "id": r[0], "student_id": r[1], "topic_id": r[2],
            "course_id": r[3],
            "status": (
                "completed"
                if r[4] == "lessons_completed" and r[13]
                else r[4]
            ),
            "current_level": r[5],
            "cycle_count": r[6],
            "evidence": json.loads(r[7] or "[]"),
            "created_at": r[8], "updated_at": r[9],
            "topic_title": r[10], "course_title": r[11],
            "topic_completed": bool(r[12]),
        } for r in rows]
    finally:
        conn.close()


def get_remedial_plan_for_student(student_id: int, plan_id: int,
                                  lessons_cycle: int | None = None):
    """Return one plan with its lessons; student_id must own the plan.

    lessons_cycle optionally restricts the returned lessons to a single
    retest cycle — the remedial UI only renders the current cycle, so this
    avoids decoding every historical lesson on each page rerun.
    """
    conn = get_connection()
    try:
        cursor = conn.cursor()
        row = _fetch_plan(cursor, plan_id)
        if not row or row[1] != student_id:
            raise PermissionError("Remedial plan not found.")
        plan = _plan_to_dict(row, _fetch_lessons(
            cursor, plan_id, cycle=lessons_cycle))
        if (
            plan["status"] == "lessons_completed"
            and _remedial_plan_has_passed_attempt(cursor, student_id, plan_id)
        ):
            plan["status"] = "completed"
        topic = cursor.execute("""
            SELECT t.title, ch.title, c.title
            FROM course_topics t
            JOIN course_chapters ch ON ch.id = t.chapter_id
            JOIN courses c ON c.id = ch.course_id
            WHERE t.id = ?
        """, (plan["topic_id"],)).fetchone()
        if topic:
            plan["topic_title"], plan["chapter_title"], plan["course_title"] = topic
        completed = cursor.execute("""
            SELECT completed FROM topic_progress
            WHERE student_id = ? AND topic_id = ?
        """, (student_id, plan["topic_id"])).fetchone()
        plan["topic_completed"] = bool(completed and completed[0])
        return plan
    finally:
        conn.close()


def get_or_create_remedial_plan(student_id: int, topic_id: int) -> dict:
    """Create (once) or return the student's remedial plan for a topic.

    Requires confirmed weakness evidence: at least 2 missed questions and
    below-80% accuracy across stored topic-quiz attempts — aligned with the
    8/10 topic-quiz pass mark so any failing score can trigger remedial.
    Watchlist-level evidence cannot create a plan.
    """
    from utils.remedial_content import build_remedial_lessons

    conn = get_connection()
    try:
        cursor = conn.cursor()
        context = _remedial_topic_context(cursor, student_id, topic_id)
        evidence, seen, missed = _remedial_evidence(
            cursor, student_id, topic_id)
        accuracy = round((seen - missed) * 100 / seen, 1) if seen else 0.0
        if missed < _REMEDIAL_MIN_MISSES or accuracy >= _REMEDIAL_MAX_ACCURACY:
            raise ValueError(
                "No confirmed weakness for this topic yet — keep practicing "
                "and try again after more quiz attempts."
            )

        existing = cursor.execute(
            "SELECT id FROM remedial_plans WHERE student_id = ? AND topic_id = ?",
            (student_id, topic_id)).fetchone()
        if existing:
            return get_remedial_plan_for_student(student_id, existing[0])

        resources = _remedial_topic_resources(cursor, topic_id)
        preferred_language = "English"
        try:
            row = cursor.execute(
                "SELECT preferred_language FROM student_learning_preferences WHERE student_id=?",
                (student_id,),
            ).fetchone()
            if row:
                preferred_language = _normalize_remedial_language(row[0])
        except Exception:
            preferred_language = "English"
        # If no persisted preference table/row, honor plan evidence language.
        if preferred_language == "English":
            try:
                plan_row = cursor.execute("SELECT evidence_json FROM remedial_plans WHERE student_id=? AND topic_id=? ORDER BY id DESC LIMIT 1", (student_id, topic_id)).fetchone()
                if plan_row:
                    ev = json.loads(plan_row[0] or "{}")
                    if isinstance(ev, dict) and ev.get("language"):
                        preferred_language = _normalize_remedial_language(ev.get("language"))
            except Exception:
                pass
        lessons = build_remedial_lessons(
            topic_title=context["topic_title"],
            chapter_title=context["chapter_title"],
            course_title=context["course_title"],
            topic_notes=context["notes"],
            important_concepts=context["important_concepts"],
            evidence=evidence,
            resources=resources,
            language=preferred_language,
        )
        evidence_snapshot = {
            "seen": seen, "missed": missed, "accuracy": accuracy,
            "language": preferred_language,
            "questions": [
                {k: e[k] for k in (
                    "question_id", "prompt", "selected_text", "correct_text",
                    "correct_answer_id", "explanation")}
                for e in evidence[:10]
            ],
        }
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if _db_backend() == "postgres":
            cursor.execute("SELECT id FROM students WHERE id = ? FOR UPDATE", (student_id,))
        # Re-verify inside the write transaction (TOCTOU guard).
        _remedial_topic_context(cursor, student_id, topic_id)
        existing_tx = cursor.execute(
            "SELECT id FROM remedial_plans WHERE student_id = ? AND topic_id = ?",
            (student_id, topic_id),
        ).fetchone()
        if existing_tx:
            conn.rollback()
            return get_remedial_plan_for_student(student_id, existing_tx[0])
        try:
            cursor.execute("""
                INSERT INTO remedial_plans (
                    student_id, topic_id, course_id, status, current_level,
                    cycle_count, evidence_json
                ) VALUES (?, ?, ?, 'active', 1, 0, ?)
            """, (student_id, topic_id, context["course_id"],
                  json.dumps(evidence_snapshot, ensure_ascii=False)))
        except sqlite3.IntegrityError:
            conn.rollback()
            existing_row = conn.execute(
                "SELECT id FROM remedial_plans WHERE student_id = ? AND topic_id = ?",
                (student_id, topic_id),
            ).fetchone()
            if existing_row:
                return get_remedial_plan_for_student(student_id, existing_row[0])
            raise
        plan_id = cursor.lastrowid
        for lesson in lessons:
            cursor.execute("""
                INSERT INTO remedial_lessons (
                    plan_id, level, cycle, title, content_json, source
                ) VALUES (?, ?, 0, ?, ?, 'fallback')
            """, (plan_id, lesson["level"], lesson["title"],
                  json.dumps(lesson, ensure_ascii=False)))
        conn.commit()
        plan = get_remedial_plan_for_student(student_id, plan_id)
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    try:
        topic_title = plan.get("topic_title") or context.get("topic_title") or "this topic"
        dispatch_student_learning_event(
            student_id, "remedial_assigned",
            f"Remedial plan assigned: {topic_title}",
            f"A personalized remedial plan was created for {topic_title}. Complete the levels to unlock the retest.",
            send_email=False,
        )
    except Exception:
        pass
    return plan


def submit_remedial_check(
    student_id: int, plan_id: int, level: int, selected_answer: str
) -> dict:
    """Score an understanding-check answer server-side.

    The student may only answer the check for the plan's current level —
    levels cannot be skipped and earlier levels cannot be retaken once
    passed. A correct answer advances current_level; a perfect level-3
    pass marks the plan lessons_completed. Nothing here touches topic
    progress, topic quiz attempts, or Phase 1 unlocking.
    """
    if type(level) is not int or level not in (1, 2, 3):
        raise ValueError("Invalid remedial level.")
    if not isinstance(selected_answer, str) or not selected_answer.strip():
        raise ValueError("Select an answer before submitting.")
    selected = selected_answer.strip()

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = _fetch_plan(cursor, plan_id)
        if not row or row[1] != student_id:
            raise PermissionError("Remedial plan not found.")
        status, current_level, cycle = row[4], row[5], row[6]
        if status != "active":
            raise ValueError("This remedial plan is already completed.")
        if level != current_level:
            raise ValueError(
                "Complete the current level's understanding check first."
            )
        lesson_row = cursor.execute("""
            SELECT content_json FROM remedial_lessons
            WHERE plan_id = ? AND level = ? AND cycle = ?
        """, (plan_id, level, cycle)).fetchone()
        if not lesson_row:
            raise ValueError("This lesson is not available yet.")
        try:
            content = json.loads(lesson_row[0] or "{}")
        except (TypeError, ValueError):
            content = {}
        content = _patch_remedial_check(content)
        check = content.get("check") or {}
        options = check.get("options") or []
        if check.get("unavailable") or not options:
            raise ValueError("This level has no understanding check available.")
        option_ids = {str(o.get("id")) for o in options if isinstance(o, dict)}
        if selected not in option_ids:
            raise ValueError("An answer contains an unknown option.")
        correct = selected == str(check.get("correct_answer"))
        new_level = current_level
        new_status = status
        if correct:
            if level >= 3:
                new_status = "lessons_completed"
            else:
                new_level = level + 1
            cursor.execute("""
                UPDATE remedial_plans
                SET current_level = ?, status = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (new_level, new_status, plan_id))
        conn.commit()
        result = {
            "passed": correct,
            "correct_answer": str(check.get("correct_answer")),
            "explanation": check.get("explanation", ""),
            "prompt": check.get("prompt", ""),
            "new_level": new_level,
            "plan_completed": new_status == "lessons_completed",
        }
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    # Student-only in-app progress note (no parent fanout/email; default matrix).
    try:
        conn2 = get_connection()
        try:
            conn2.execute("BEGIN IMMEDIATE")
            cur2 = conn2.cursor()
            title = f"Remedial level {level} {'passed' if result['passed'] else 'not passed'}"
            msg = (
                f"You {'passed' if result['passed'] else 'did not pass'} the Level {level} understanding check."
                + (" Next level unlocked." if result['passed'] and not result['plan_completed'] else "")
                + (" All remedial lessons completed. You can take the retest." if result['plan_completed'] else "")
            )
            _insert_notification(cur2, student_id, "remedial_progress", title, msg)
            conn2.commit()
        except Exception:
            conn2.rollback()
            raise
        finally:
            conn2.close()
    except Exception:
        pass
    return result


# ------------------------------------------------------------------
# Remedial learning — adaptive cycles (Phase 2b R3)
# ------------------------------------------------------------------


def _remedial_retest_evidence(cursor, student_id, plan_id):
    """Missed-question evidence from this plan's remedial retest attempts.

    Latest attempt's misses come first so new cycles target the student's
    most recent misunderstandings. Returns the same evidence shape as
    _remedial_evidence.
    """
    rows = cursor.execute("""
        SELECT a.id, a.quiz_id, a.answers_json
        FROM remedial_attempts a
        JOIN remedial_quizzes q ON q.id = a.quiz_id
        WHERE a.student_id = ? AND q.plan_id = ?
        ORDER BY a.id DESC
    """, (student_id, plan_id)).fetchall()
    questions_by_quiz = {}
    missed = {}
    for attempt_id, quiz_id, answers_raw in rows:
        if quiz_id not in questions_by_quiz:
            questions_by_quiz[quiz_id] = cursor.execute("""
                SELECT id, prompt, options_json, correct_answer,
                       explanation, marks
                FROM remedial_quiz_questions WHERE quiz_id = ?
            """, (quiz_id,)).fetchall()
        try:
            answers = json.loads(answers_raw or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(answers, dict):
            continue
        for qid, prompt, options_raw, correct, expl, marks in \
                questions_by_quiz[quiz_id]:
            key = f"r{qid}"
            if key in missed:
                continue  # earlier (older) attempt already recorded
            selected = str(answers.get(str(qid), ""))
            if selected == str(correct):
                continue
            try:
                options = json.loads(options_raw or "[]")
            except (TypeError, ValueError):
                options = []
            option_text = {
                str(o.get("id")): str(o.get("text", ""))
                for o in options if isinstance(o, dict)
            }
            missed[key] = {
                "question_id": qid,
                "prompt": prompt,
                "selected_text": option_text.get(selected, ""),
                "correct_text": option_text.get(str(correct), ""),
                "correct_answer_id": str(correct),
                "explanation": expl or "",
                "options": [
                    {"id": str(o.get("id")), "text": str(o.get("text", ""))}
                    for o in options if isinstance(o, dict)
                ],
                "attempt_id": attempt_id,
            }
    return list(missed.values())


def _remedial_cycle_evidence(cursor, student_id, topic_id, plan_id):
    """Merged evidence for a new cycle: latest retest misses first,
    then the original topic-quiz misses."""
    retest_evidence = _remedial_retest_evidence(cursor, student_id, plan_id)
    original_evidence, _, _ = _remedial_evidence(cursor, student_id, topic_id)
    return retest_evidence + original_evidence


def _advance_remedial_cycle(cursor, student_id, plan):
    """Start the next remedial cycle after a failed retest.

    Runs inside the caller's transaction: bumps cycle_count, resets to
    level 1, deactivates the failed cycle's quiz (preserved for history),
    and generates fresh fallback lessons for the new cycle from merged
    latest-miss evidence. Never deletes attempts or quizzes.
    """
    from utils.remedial_content import build_remedial_lessons

    plan_id, topic_id = plan[0], plan[2]
    new_cycle = int(plan[6]) + 1
    topic_ctx = _remedial_topic_context(cursor, student_id, topic_id)
    evidence = _remedial_cycle_evidence(cursor, student_id, topic_id, plan_id)
    resources = _remedial_topic_resources(cursor, topic_id)
    preferred_language = "English"
    try:
        row = cursor.execute(
            "SELECT preferred_language FROM student_learning_preferences WHERE student_id=?",
            (student_id,),
        ).fetchone()
        if row:
            preferred_language = _normalize_remedial_language(row[0])
    except Exception:
        preferred_language = "English"
    if preferred_language == "English":
        try:
            ev = json.loads(plan[7] or "{}") if len(plan) > 7 else {}
            if isinstance(ev, dict) and ev.get("language"):
                preferred_language = _normalize_remedial_language(ev.get("language"))
        except Exception:
            pass
    lessons = build_remedial_lessons(
        topic_title=topic_ctx["topic_title"],
        chapter_title=topic_ctx["chapter_title"],
        course_title=topic_ctx["course_title"],
        topic_notes=topic_ctx["notes"],
        important_concepts=topic_ctx["important_concepts"],
        evidence=evidence,
        resources=resources,
        cycle=new_cycle,
        language=preferred_language,
    )
    cursor.execute("""
        UPDATE remedial_quizzes SET is_active = 0 WHERE plan_id = ?
    """, (plan_id,))
    for lesson in lessons:
        cursor.execute("""
            INSERT INTO remedial_lessons (
                plan_id, level, cycle, title, content_json, source
            ) VALUES (?, ?, ?, ?, ?, 'fallback')
        """, (plan_id, lesson["level"], new_cycle, lesson["title"],
              json.dumps(lesson, ensure_ascii=False)))
    cursor.execute("""
        UPDATE remedial_plans
        SET cycle_count = ?, current_level = 1, status = 'active',
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (new_cycle, plan_id))


def get_remedial_attempt_history(student_id: int, plan_id: int):
    """All retest attempts for one plan, oldest first (read-only)."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _remedial_plan_row_for_student(cursor, student_id, plan_id)
        rows = cursor.execute("""
            SELECT a.id, q.title, a.score, a.total_marks, a.percentage,
                   a.passed, a.attempted_at, q.plan_id
            FROM remedial_attempts a
            JOIN remedial_quizzes q ON q.id = a.quiz_id
            WHERE a.student_id = ? AND q.plan_id = ?
            ORDER BY a.id
        """, (student_id, plan_id)).fetchall()
        return [{
            "attempt_id": r[0], "quiz_title": r[1], "score": r[2],
            "total_marks": r[3], "percentage": r[4], "passed": bool(r[5]),
            "attempted_at": r[6],
        } for r in rows]
    finally:
        conn.close()


# ------------------------------------------------------------------
# Remedial learning — AI lessons + fresh retest (Phase 2b R2)
# ------------------------------------------------------------------

_REMEDIAL_RETEST_PASS_PCT = 80.0  # 8/10 mastery, aligned with Phase 1 floor
_REMEDIAL_GEN_COOLDOWN_SECONDS = 30 * 60  # retry Gemini lesson gen after 30 min


def _remedial_plan_supports_completed_status(cursor) -> bool:
    """True when remedial_plans.status CHECK allows 'completed'
    (i.e. migrate_remedial_plan_completed_status has been applied)."""
    sql_text = _table_schema_sql(cursor, "remedial_plans")
    return bool(sql_text and "'completed'" in sql_text)


def _remedial_plan_has_passed_attempt(cursor, student_id, plan_id) -> bool:
    """True once the student has a passed attempt on any quiz belonging
    to this remedial plan — the terminal-state marker that also keeps
    pre-migration databases (status stuck at 'lessons_completed') from
    regenerating or re-offering the retest."""
    return cursor.execute("""
        SELECT 1 FROM remedial_attempts a
        JOIN remedial_quizzes q ON q.id = a.quiz_id
        WHERE q.plan_id = ? AND a.student_id = ? AND a.passed = 1
        LIMIT 1
    """, (plan_id, student_id)).fetchone() is not None


def _remedial_plan_row_for_student(cursor, student_id, plan_id):
    row = _fetch_plan(cursor, plan_id)
    if not row or row[1] != student_id:
        raise PermissionError("Remedial plan not found.")
    return row


def _normalize_remedial_language(language):
    lang = str(language or "English").strip().lower()
    if lang in {"hi", "hindi"}:
        return "Hindi"
    if lang in {"mr", "marathi"}:
        return "Marathi"
    return "English"


def ensure_student_learning_preferences_schema():
    """Additive schema for student learning preferences (language etc.)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS student_learning_preferences (
                student_id INTEGER PRIMARY KEY,
                preferred_language TEXT NOT NULL DEFAULT 'English',
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (student_id) REFERENCES students(id)
            )
        """)
        conn.commit()
    finally:
        conn.close()


def get_student_preferred_language(student_id: int) -> str:
    try:
        conn = get_connection()
    except Exception:
        return "English"
    try:
        row = conn.execute(
            "SELECT preferred_language FROM student_learning_preferences WHERE student_id=?",
            (student_id,),
        ).fetchone()
        if not row:
            return "English"
        return _normalize_remedial_language(row[0])
    except sqlite3.Error:
        return "English"
    finally:
        conn.close()


def set_student_preferred_language(student_id: int, language: str) -> str:
    """Persist language preference only when the additive schema exists.
    Does not create schema automatically (live DB safety)."""
    lang = _normalize_remedial_language(language)
    conn = get_connection()
    try:
        has_table = _table_exists(conn.cursor(), "student_learning_preferences")
        if not has_table:
            return lang
        conn.execute("""
            INSERT INTO student_learning_preferences (student_id, preferred_language, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(student_id) DO UPDATE SET
                preferred_language=excluded.preferred_language,
                updated_at=CURRENT_TIMESTAMP
        """, (student_id, lang))
        conn.commit()
        return lang
    finally:
        conn.close()


def _remedial_gen_context(cursor, plan, topic_ctx):
    """Anonymized generation context - no student identifiers.

    Cycle 0 uses the original topic-quiz miss snapshot stored on the
    plan. Later adaptive cycles use the merged cycle evidence instead:
    latest failed-retest misses first (newest attempt wins), then
    earlier retest misses, then original quiz misses as support.
    """
    evidence = plan.get("evidence") or {}
    questions = evidence.get("questions") if isinstance(evidence, dict) else []
    cycle = int(plan.get("cycle_count") or 0)
    if cycle >= 1:
        merged = _remedial_cycle_evidence(
            cursor, plan["student_id"], plan["topic_id"], plan["id"])
        questions = [
            {k: e.get(k) for k in (
                "question_id", "prompt", "selected_text", "correct_text",
                "correct_answer_id", "explanation")}
            for e in merged[:10]
        ] or questions
    language = "English"
    try:
        row = cursor.execute(
            "SELECT preferred_language FROM student_learning_preferences WHERE student_id=?",
            (plan["student_id"],),
        ).fetchone()
        if row:
            language = _normalize_remedial_language(row[0])
    except Exception:
        # No schema/table or read issue - fall back to plan evidence language.
        lang_from_evidence = (evidence or {}).get("language") if isinstance(evidence, dict) else None
        if lang_from_evidence:
            language = _normalize_remedial_language(lang_from_evidence)
        else:
            language = "English"
    # If table exists but no pref set, still honor plan evidence language.
    if language == "English":
        lang_from_evidence = (evidence or {}).get("language") if isinstance(evidence, dict) else None
        if lang_from_evidence:
            language = _normalize_remedial_language(lang_from_evidence)
    return {
        "topic_title": topic_ctx["topic_title"],
        "chapter_title": topic_ctx["chapter_title"],
        "course_title": topic_ctx["course_title"],
        "notes": topic_ctx["notes"],
        "important_concepts": topic_ctx["important_concepts"],
        "evidence": questions or [],
        "resources": _remedial_topic_resources(cursor, plan["topic_id"]),
        "language": language,
    }


def _lesson_gen_on_cooldown(cursor, plan_id, level, cycle):
    """True when the last Gemini lesson-generation failure for this
    plan+level+cycle is still inside the cooldown window."""
    row = cursor.execute("""
        SELECT failed_at FROM remedial_gen_cooldowns
        WHERE plan_id = ? AND level = ? AND cycle = ?
    """, (plan_id, level, cycle)).fetchone()
    return bool(row) and (
        time.time() - float(row[0]) < _REMEDIAL_GEN_COOLDOWN_SECONDS
    )


def _record_lesson_gen_failure(conn, plan_id, level, cycle):
    """Start/extend the generation cooldown after a failed attempt."""
    conn.execute("""
        INSERT INTO remedial_gen_cooldowns
            (plan_id, level, cycle, failed_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(plan_id, level, cycle) DO UPDATE SET
            failed_at = excluded.failed_at
    """, (plan_id, level, cycle, time.time()))
    conn.commit()


def _clear_lesson_gen_cooldown(cursor, plan_id, level, cycle):
    cursor.execute("""
        DELETE FROM remedial_gen_cooldowns
        WHERE plan_id = ? AND level = ? AND cycle = ?
    """, (plan_id, level, cycle))


def upgrade_remedial_lesson(student_id: int, plan_id: int, level: int):
    """Try to replace a fallback lesson with a Gemini-personalized one.

    Safe by design: any generation/validation failure keeps the existing
    deterministic fallback lesson. Generated once per level — the stored
    'gemini' source prevents repeat API calls. Only verified topic
    resources are attached; the model cannot invent URLs.
    """
    from utils.remedial_gen import generate_level_lesson

    if type(level) is not int or level not in (1, 2, 3):
        raise ValueError("Invalid remedial level.")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        row = _remedial_plan_row_for_student(cursor, student_id, plan_id)
        status, current_level, cycle = row[4], row[5], row[6]
        if status != "active" or level > current_level:
            raise PermissionError("This lesson level is not available yet.")
        lesson_row = cursor.execute("""
            SELECT id, content_json, source FROM remedial_lessons
            WHERE plan_id = ? AND level = ? AND cycle = ?
        """, (plan_id, level, cycle)).fetchone()
        if not lesson_row:
            raise ValueError("This lesson is not available yet.")
        lesson_id, content_raw, source = lesson_row
        try:
            content = json.loads(content_raw or "{}")
        except (TypeError, ValueError):
            content = {}
        content = _patch_remedial_check(content)
        if source == "gemini":
            return {"level": level, "content": content, "source": source}
        # Cooldown: a recent generation failure for this exact
        # plan+level+cycle means no new API call until it expires.
        if _lesson_gen_on_cooldown(cursor, plan_id, level, cycle):
            return {"level": level, "content": content, "source": source}

        topic_ctx = _remedial_topic_context(
            cursor, student_id, row[2])
        plan_dict = _plan_to_dict(row)
        gen_context = _remedial_gen_context(cursor, plan_dict, topic_ctx)
        gen_context["level"] = level
        try:
            lesson = generate_level_lesson(gen_context)
        except Exception:
            lesson = None
        if lesson is None:
            _record_lesson_gen_failure(conn, plan_id, level, cycle)
            return {"level": level, "content": content, "source": source}

        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE remedial_lessons
            SET content_json = ?, source = 'gemini'
            WHERE id = ?
        """, (json.dumps(lesson, ensure_ascii=False), lesson_id))
        _clear_lesson_gen_cooldown(cursor, plan_id, level, cycle)
        conn.commit()
        return {"level": level, "content": lesson, "source": "gemini"}
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def _retest_quiz_payload(cursor, quiz_id):
    quiz = cursor.execute("""
        SELECT id, title, passing_pct FROM remedial_quizzes
        WHERE id = ? AND is_active = 1
    """, (quiz_id,)).fetchone()
    if not quiz:
        return None
    rows = cursor.execute("""
        SELECT id, prompt, options_json FROM remedial_quiz_questions
        WHERE quiz_id = ? ORDER BY position, id
    """, (quiz_id,)).fetchall()
    return {
        "id": quiz[0], "title": quiz[1], "passing_pct": quiz[2],
        "questions": [{
            "id": r[0], "prompt": r[1],
            "options": json.loads(r[2] or "[]"),
        } for r in rows],
    }


def get_remedial_retest_for_student(student_id: int, plan_id: int):
    """Return the plan's active retest quiz (without answers), or None."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        row = _remedial_plan_row_for_student(cursor, student_id, plan_id)
        if row[4] != "lessons_completed":
            return None
        if _remedial_plan_has_passed_attempt(cursor, student_id, plan_id):
            return None
        quiz_row = cursor.execute("""
            SELECT id FROM remedial_quizzes
            WHERE plan_id = ? AND is_active = 1
            ORDER BY id DESC LIMIT 1
        """, (plan_id,)).fetchone()
        if not quiz_row:
            return None
        return _retest_quiz_payload(cursor, quiz_row[0])
    finally:
        conn.close()


def get_or_create_remedial_retest(student_id: int, plan_id: int) -> dict:
    """Generate (once) or return the plan's fresh 10-question retest.

    All previously seen questions for this topic — the original topic
    quiz and every earlier remedial retest — are forbidden inputs to the
    generator, and generated questions are validated against them plus
    each other. If 10 valid distinct questions cannot be produced, a
    ValueError is raised and NOTHING is stored.
    """
    from utils.remedial_gen import generate_retest_questions, RETEST_SIZE

    conn = get_connection()
    try:
        cursor = conn.cursor()
        row = _remedial_plan_row_for_student(cursor, student_id, plan_id)
        if row[4] != "lessons_completed":
            raise PermissionError(
                "Complete all three remedial levels before the retest."
            )
        if _remedial_plan_has_passed_attempt(cursor, student_id, plan_id):
            raise PermissionError(
                "This remedial retest has already been passed."
            )
        topic_id, course_id = row[2], row[3]
        topic_ctx = _remedial_topic_context(cursor, student_id, topic_id)
        # Batch 2 resource gate applies before opening retest.
        enrollment_row = cursor.execute("""
            SELECT id FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id)).fetchone()
        if not enrollment_row:
            raise PermissionError("Not enrolled in this course.")
        if not are_all_topic_resources_completed(student_id, enrollment_row[0], topic_id):
            raise PermissionError(
                "Complete all required learning resources before taking this retest."
            )

        existing = cursor.execute("""
            SELECT id FROM remedial_quizzes
            WHERE plan_id = ? AND is_active = 1
            ORDER BY id DESC LIMIT 1
        """, (plan_id,)).fetchone()
        if existing:
            payload = _retest_quiz_payload(cursor, existing[0])
            if payload and len(payload["questions"]) == RETEST_SIZE:
                return payload

        forbidden = [r[0] for r in cursor.execute("""
            SELECT qq.prompt
            FROM topic_quiz_questions qq
            JOIN topic_quizzes q ON q.id = qq.quiz_id
            WHERE q.topic_id = ?
        """, (topic_id,)).fetchall()]
        forbidden += [r[0] for r in cursor.execute("""
            SELECT rq.prompt
            FROM remedial_quiz_questions rq
            JOIN remedial_quizzes rqq ON rqq.id = rq.quiz_id
            WHERE rqq.plan_id = ?
        """, (plan_id,)).fetchall()]

        plan_dict = _plan_to_dict(row)
        gen_context = _remedial_gen_context(cursor, plan_dict, topic_ctx)
        questions = generate_retest_questions(gen_context, forbidden)
        if questions is None or len(questions) != RETEST_SIZE:
            raise ValueError(
                "A fresh retest could not be generated right now. "
                "Please try again later or ask your teacher for practice "
                "questions on this topic."
            )

        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        # Acquire row lock on PostgreSQL first so concurrent retest/submit requests serialize.
        plan_lock_sql = (
            "SELECT status FROM remedial_plans WHERE id = ? FOR UPDATE"
            if _db_backend() == "postgres"
            else "SELECT status FROM remedial_plans WHERE id = ?"
        )
        latest = cursor.execute(plan_lock_sql, (plan_id,)).fetchone()
        _remedial_plan_row_for_student(cursor, student_id, plan_id)
        if not latest or latest[0] != "lessons_completed":
            raise PermissionError("This remedial plan is no longer active.")
        if _remedial_plan_has_passed_attempt(cursor, student_id, plan_id):
            raise PermissionError("This remedial retest has already been passed.")
        existing_tx = cursor.execute("""
            SELECT id FROM remedial_quizzes
            WHERE plan_id = ? AND is_active = 1
            ORDER BY id DESC LIMIT 1
        """, (plan_id,)).fetchone()
        if existing_tx:
            payload = _retest_quiz_payload(cursor, existing_tx[0])
            if payload and len(payload["questions"]) == RETEST_SIZE:
                conn.rollback()
                return payload
        cursor.execute("""
            INSERT INTO remedial_quizzes (plan_id, title, passing_pct, is_active)
            VALUES (?, ?, ?, 1)
        """, (plan_id, f"Remedial Retest — {topic_ctx['topic_title']}",
              int(_REMEDIAL_RETEST_PASS_PCT)))
        quiz_id = cursor.lastrowid
        cursor.executemany("""
            INSERT INTO remedial_quiz_questions (
                quiz_id, prompt, options_json, correct_answer,
                explanation, marks, position
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, [
            (quiz_id, q["prompt"], json.dumps(q["options"], ensure_ascii=False),
             q["correct_answer"], q["explanation"], q["marks"], q["position"])
            for q in questions
        ])
        conn.commit()
        return _retest_quiz_payload(conn.cursor(), quiz_id)
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def submit_remedial_quiz_attempt(
    student_id: int, quiz_id: int, answers: dict
) -> dict:
    """Score a remedial retest server-side and apply Phase 1 mastery.

    Enforces: quiz belongs to the student's own completed remedial plan,
    course enrollment + publication, and Phase 1 sequential unlock for
    the topic. A pass at >= 80% (8/10) writes topic_progress through the
    SAME shared completion path as topic quizzes — sticky completion,
    once-ever XP, enrollment recompute, certificate check. Original
    topic_quiz_attempts rows are never touched.
    """
    if not isinstance(answers, dict):
        raise ValueError("Quiz answers must be submitted as a question-to-answer map.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        quiz = cursor.execute("""
            SELECT rq.plan_id, rq.title, rq.is_active
            FROM remedial_quizzes rq WHERE rq.id = ?
        """, (quiz_id,)).fetchone()
        if not quiz or not quiz[2]:
            raise PermissionError("This retest is unavailable.")
        locked_plan_id = quiz[0]
        if _db_backend() == "postgres":
            cursor.execute("SELECT id FROM remedial_plans WHERE id = ? FOR UPDATE", (locked_plan_id,))
            quiz = cursor.execute("""
                SELECT rq.plan_id, rq.title, rq.is_active
                FROM remedial_quizzes rq WHERE rq.id = ?
            """, (quiz_id,)).fetchone()
            if not quiz or not quiz[2] or quiz[0] != locked_plan_id:
                raise PermissionError("This retest is unavailable.")
        plan = _remedial_plan_row_for_student(cursor, student_id, quiz[0])
        if plan[4] != "lessons_completed" or _remedial_plan_has_passed_attempt(cursor, student_id, quiz[0]):
            raise PermissionError(
                "Complete all three remedial levels before the retest."
            )
        topic_id, course_id = plan[2], plan[3]
        # Phase 1 guards: enrollment, published course, sequential unlock.
        cursor.execute("""
            SELECT 1 FROM enrollments e
            JOIN courses c ON c.id = e.course_id
            WHERE e.student_id = ? AND e.course_id = ?
              AND c.is_active = 1 AND c.publication_status = 'published'
        """, (student_id, course_id))
        if not cursor.fetchone():
            raise PermissionError("This course is unavailable to the student.")
        if not _topic_is_unlocked(cursor, student_id, course_id, topic_id):
            raise PermissionError(
                "Complete the previous topic and pass its quiz to unlock this topic."
            )
        # Batch 2 resource gate also applies to remedial retests.
        enrollment_row = cursor.execute("""
            SELECT id FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id)).fetchone()
        if not enrollment_row:
            raise PermissionError("Not enrolled in this course.")
        if not are_all_topic_resources_completed(student_id, enrollment_row[0], topic_id):
            raise PermissionError(
                "Complete all required learning resources before taking this retest."
            )
        rows = cursor.execute("""
            SELECT id, options_json, correct_answer, marks, explanation
            FROM remedial_quiz_questions WHERE quiz_id = ?
            ORDER BY position, id
        """, (quiz_id,)).fetchall()
        if not rows:
            raise ValueError("This retest has no questions.")
        score = total = 0
        feedback = []
        for qid, options_raw, correct, marks, expl in rows:
            try:
                options = json.loads(options_raw or "[]")
            except (TypeError, ValueError):
                options = []
            allowed = {str(o.get("id")) for o in options if isinstance(o, dict)}
            selected = str(answers.get(str(qid), answers.get(qid, "")))
            if not selected or selected not in allowed:
                raise ValueError("Answer every question before submitting.")
            is_correct = selected == str(correct)
            total += marks
            score += marks if is_correct else 0
            feedback.append({
                "question_id": qid, "correct": is_correct,
                "correct_answer": str(correct), "explanation": expl or "",
            })
        percentage = round(score * 100 / total, 1)
        passed = percentage >= _REMEDIAL_RETEST_PASS_PCT
        cursor.execute("""
            INSERT INTO remedial_attempts (
                quiz_id, student_id, answers_json, score, total_marks,
                percentage, passed
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (quiz_id, student_id, json.dumps(
            {str(k): str(v) for k, v in answers.items()}),
            score, total, percentage, int(passed)))
        attempt_id = cursor.lastrowid
        topic_completed = _record_topic_mastery_completion(
            cursor, student_id, course_id, topic_id, percentage,
            _REMEDIAL_RETEST_PASS_PCT)
        new_cycle = None
        if passed:
            # Terminal state: deactivate this retest and mark the plan
            # completed (or rely on the passed-attempt guard on schemas
            # where the status CHECK does not yet allow 'completed').
            cursor.execute(
                "UPDATE remedial_quizzes SET is_active = 0 WHERE id = ?",
                (quiz_id,))
            plan_status = (
                "completed"
                if _remedial_plan_supports_completed_status(cursor)
                else "lessons_completed"
            )
            cursor.execute("""
                UPDATE remedial_plans
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (plan_status, plan[0]))
        else:
            # Adaptive cycle (R3): preserve this attempt, then start the
            # next personalized cycle — new lessons from latest misses,
            # old quiz deactivated but retained for history.
            _advance_remedial_cycle(cursor, student_id, plan)
            new_cycle = int(plan[6]) + 1
        conn.commit()
        result = {
            "attempt_id": attempt_id, "score": score, "total_marks": total,
            "percentage": percentage, "passed": passed,
            "topic_completed": topic_completed,
            "mastery_pct": _REMEDIAL_RETEST_PASS_PCT,
            "new_cycle": new_cycle,
            "feedback": feedback,
        }
        quiz_title = quiz[1] if quiz and len(quiz) > 1 else "Remedial retest"
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    # Notification integration (post-commit, non-blocking)
    try:
        outcome = "passed" if result["passed"] else "did not pass"
        dispatch_student_learning_event(
            student_id, "quiz_result",
            f"Remedial retest result: {quiz_title}",
            f"Scored {result['score']}/{result['total_marks']} ({result['percentage']}%) - {outcome}.",
            send_email=True,
            event_key=f"remedial_attempt:{result['attempt_id']}",
        )
    except Exception:
        pass
    if result.get("topic_completed"):
        try:
            topic_label = None
            try:
                conn2 = get_connection()
                row = conn2.execute("SELECT title FROM course_topics WHERE id=?", (topic_id,)).fetchone()
                conn2.close()
                if row and row[0]:
                    topic_label = row[0]
            except Exception:
                pass
            topic_label = topic_label or quiz_title
            dispatch_student_learning_event(
                student_id, "topic_completed",
                f"Topic completed: {topic_label}",
                f"You completed {topic_label} by passing the remedial retest ({result['percentage']}%).",
                send_email=False,
            )
        except Exception:
            pass
    if result["passed"]:
        try:
            issue_course_certificate(student_id, course_id)
        except Exception:
            pass
    return result


def get_topic_quiz_attempts_for_teacher(teacher_id: int, course_id: int):
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT course_type, program_code FROM courses
            WHERE id = ?
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise PermissionError("The teacher cannot view this course.")
        _assert_teacher_can_manage_course(
            cursor, teacher_id, course[1], course_id
        )
        rows = cursor.execute("""
            SELECT s.name, q.title, attempt.score, attempt.total_marks,
                   attempt.percentage, attempt.passed, attempt.attempted_at
            FROM topic_quiz_attempts attempt
            JOIN topic_quizzes q ON q.id = attempt.quiz_id
            JOIN course_topics topic ON topic.id = q.topic_id
            JOIN course_chapters ch ON ch.id = topic.chapter_id
            JOIN students s ON s.id = attempt.student_id
            WHERE ch.course_id = ?
            ORDER BY attempt.attempted_at DESC
        """, (course_id,)).fetchall()
        return [{
            "student_name": row[0], "quiz_title": row[1],
            "score": row[2], "total_marks": row[3],
            "percentage": row[4], "passed": bool(row[5]),
            "attempted_at": row[6],
        } for row in rows]
    finally:
        conn.close()


def get_parent_emails_for_student(student_id: int):
    """Returns the registered parent email addresses linked to a student."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT parent_email
        FROM parents
        WHERE student_id = ?
        ORDER BY id
    """, (student_id,))
    rows = cursor.fetchall()
    conn.close()
    return [row[0] for row in rows if row[0]]


def update_student_profile(student_id: int, name: str, goal: str, skill_level: str):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE students
        SET name = ?, goal = ?, skill_level = ?
        WHERE id = ?
    """, (name, goal, skill_level, student_id))
    conn.commit()
    conn.close()


def add_student_xp(student_id: int, points: int):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE students
        SET xp_points = xp_points + ?
        WHERE id = ?
    """, (points, student_id))
    conn.commit()
    conn.close()


# -------------------------------------------------------------
# COURSES & ENROLLMENT
# -------------------------------------------------------------

def get_all_courses():
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT c.id, c.title, c.slug, c.category, c.level, c.duration,
               c.description, c.modules_json, c.icon, c.course_type,
               c.program_code, c.academic_year, c.semester_or_year, c.teacher_id,
               c.is_active, c.skill_track, c.publication_status, c.learning_objectives,
               c.completion_pct_required, c.quiz_pass_pct_required, t.name
        FROM courses c
        LEFT JOIN teachers t ON t.id = c.teacher_id
        ORDER BY c.id ASC
    """)
    rows = cursor.fetchall()
    conn.close()

    courses = []
    for r in rows:
        courses.append({
            "id": r[0],
            "title": r[1],
            "slug": r[2],
            "category": r[3],
            "level": r[4],
            "duration": r[5],
            "description": r[6],
            "modules": json.loads(r[7]),
            "icon": r[8],
            "course_type": r[9],
            "program_code": r[10],
            "academic_year": r[11],
            "semester_or_year": r[12],
            "teacher_id": r[13],
            "is_active": bool(r[14]),
            "skill_track": r[15],
            "publication_status": r[16],
            "learning_objectives": r[17],
            "completion_pct_required": r[18],
            "quiz_pass_pct_required": r[19],
            "teacher_name": r[20],
        })
    return courses


def get_featured_courses(limit: int = 6) -> list[dict]:
    """Lightweight homepage query: published, active courses for display cards.

    Selects only the columns the public homepage renders — no modules_json
    parsing and no draft/inactive rows — so the landing page stays fast.
    """
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT c.id, c.title, c.category, c.level, c.duration,
               c.description, c.icon
        FROM courses c
        WHERE c.is_active = 1 AND c.publication_status = 'published'
        ORDER BY c.id ASC
        LIMIT ?
    """, (int(limit),))
    rows = cursor.fetchall()
    conn.close()
    return [
        {
            "id": r[0],
            "title": r[1],
            "category": r[2],
            "level": r[3],
            "duration": r[4],
            "description": r[5],
            "icon": r[6],
        }
        for r in rows
    ]


def get_lesson_resources(course_id: int, student_id: int):
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 1
            FROM enrollments e
            JOIN courses c ON c.id = e.course_id
            WHERE e.course_id = ? AND e.student_id = ?
              AND c.is_active = 1 AND c.publication_status = 'published'
        """, (course_id, student_id))
        if not cursor.fetchone():
            raise PermissionError("This course's lesson resources are unavailable.")
        cursor.execute("""
            SELECT module_id, learning_objectives, notes, video_title, video_url,
                   video_provider, video_verified
            FROM lesson_resources
            WHERE course_id = ?
            ORDER BY module_id
        """, (course_id,))
        rows = cursor.fetchall()
    finally:
        conn.close()
    return {
        row[0]: {
            "objectives": row[1],
            "notes": row[2],
            "video_title": row[3],
            "video_url": row[4],
            "video_provider": row[5],
            "video_verified": bool(row[6]),
        }
        for row in rows
    }


def get_student_enrollments(student_id: int):
    create_tables()
    conn = get_connection()
    enrolled = []
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.title, c.slug, c.category, c.level, c.duration, c.description,
                   c.modules_json, c.icon, e.progress_pct, e.completed_modules, e.last_accessed,
                   c.course_type, c.program_code, c.academic_year, c.semester_or_year,
                   c.teacher_id, t.name, c.publication_status, c.is_active
            FROM courses c
            JOIN enrollments e ON c.id = e.course_id
            LEFT JOIN teachers t ON t.id = c.teacher_id
            WHERE e.student_id = ?
            ORDER BY e.last_accessed DESC
        """, (student_id,))
        rows = cursor.fetchall()

        for row in rows:
            modules = json.loads(row[7])
            completed_ids, _ = _read_module_progress(row[10])
            detail = _course_progress_detail(
                cursor, student_id, row[0], modules, completed_ids
            )
            enrolled.append({
                "id": row[0],
                "course_id": row[0],
                "title": row[1],
                "slug": row[2],
                "category": row[3],
                "level": row[4],
                "duration": row[5],
                "description": row[6],
                "modules": modules,
                "icon": row[8],
                "progress_pct": detail["progress_pct"],
                "topic_completed": detail["topic_completed"],
                "topic_total": detail["topic_total"],
                "module_completed": detail["module_completed"],
                "module_total": detail["module_total"],
                "completed_modules": completed_ids,
                "last_accessed": row[11],
                "course_type": row[12],
                "program_code": row[13],
                "academic_year": row[14],
                "semester_or_year": row[15],
                "teacher_id": row[16],
                "teacher_name": row[17],
                "publication_status": row[18],
                "is_active": bool(row[19]),
            })
    finally:
        conn.close()
    return enrolled


def enroll_student_in_course(student_id: int, course_id: int):
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.course_type, c.program_code, c.academic_year, c.semester_or_year,
                   c.is_active, c.publication_status
            FROM courses c WHERE c.id = ?
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise ValueError("The course does not exist.")
        if not course[4] or course[5] != "published":
            raise PermissionError("This course is not currently open for enrollment.")
        if course[0] == "academic":
            cursor.execute("""
                SELECT program_code
                FROM student_academic_profiles WHERE student_id = ?
            """, (student_id,))
            profile = cursor.fetchone()
            if not profile or profile[0] != course[1]:
                raise PermissionError(
                    "This academic course does not match your program."
                )
            if course[1] in ("BSc", "BA"):
                raise PermissionError(
                    "Discipline-specific access is not yet mapped for this programme."
                )
        cursor.execute("""
            INSERT OR IGNORE INTO enrollments (
                student_id, course_id, progress_pct, completed_modules
            ) VALUES (?, ?, 0, '[]')
        """, (student_id, course_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_module_completion(student_id: int, course_id: int, module_id: int, completed: bool):
    if not isinstance(completed, bool):
        raise ValueError("Lesson completion must be a boolean.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT title, modules_json FROM courses "
            "WHERE id = ? AND is_active = 1 AND publication_status = 'published'",
            (course_id,),
        )
        course_row = cursor.fetchone()
        if not course_row:
            raise PermissionError("This course is unavailable to the student.")

        course_title, modules_json = course_row
        all_modules = json.loads(modules_json)
        module = next((item for item in all_modules if item["id"] == module_id), None)
        if not module:
            conn.rollback()
            return None
        cursor.execute("""
            SELECT completed_modules FROM enrollments WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id))
        row = cursor.fetchone()
        if row is None:
            raise PermissionError("Enroll in this course before recording lesson progress.")

        completed_ids, xp_awarded_ids = _read_module_progress(row[0])
        was_completed = module_id in completed_ids
        newly_completed = completed and not was_completed
        if newly_completed:
            completed_ids.append(module_id)
        elif not completed and was_completed:
            completed_ids.remove(module_id)
        if was_completed:
            xp_awarded_ids.add(module_id)
        xp_awarded = newly_completed and module_id not in xp_awarded_ids
        if xp_awarded:
            xp_awarded_ids.add(module_id)

        new_pct = _calculate_course_progress(
            cursor, student_id, course_id, all_modules, completed_ids
        )

        cursor.execute("""
            UPDATE enrollments
            SET progress_pct = ?, completed_modules = ?, last_accessed = CURRENT_TIMESTAMP
            WHERE student_id = ? AND course_id = ?
        """, (
            new_pct, _write_module_progress(completed_ids, xp_awarded_ids),
            student_id, course_id,
        ))
        if xp_awarded:
            cursor.execute(
                "UPDATE students SET xp_points = xp_points + 25 WHERE id = ?",
                (student_id,),
            )

        completed_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z") if newly_completed else None
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if new_pct == 100:
        issue_course_certificate(student_id, course_id)

    if newly_completed and new_pct == 100:
        try:
            dispatch_student_learning_event(
                student_id, "course_completed",
                f"Course completed: {course_title}",
                f"{course_title} — 100% complete!",
                send_email=True)
        except Exception:
            pass

    return {
        "newly_completed": newly_completed,
        "progress_pct": new_pct,
        "student_id": student_id,
        "course_title": course_title,
        "module_title": module["title"],
        "completed_at": completed_at,
    }


# -------------------------------------------------------------
# ASSESSMENTS & RECOMMENDATIONS
# -------------------------------------------------------------

def save_assessment_result(student_id: int, topic: str, score: int, total: int, weak_areas: str, feedback: str):
    conn = get_connection()
    cursor = conn.cursor()
    pct = round((score / total) * 100, 1)

    cursor.execute("""
        INSERT INTO assessments (student_id, topic, score, total, percentage, weak_areas, feedback)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (student_id, topic, score, total, pct, weak_areas, feedback))

    # Add XP
    xp_earned = score * 25
    cursor.execute("UPDATE students SET xp_points = xp_points + ? WHERE id = ?", (xp_earned, student_id))

    # Auto-generate dynamic recommendation
    if pct < 70:
        rec_title = f"Review Fundamental Concepts in {topic}"
        rec_reason = f"Your assessment score was {pct}%. Focus on {weak_areas} to strengthen your core intuition."
        priority = "High"
    else:
        rec_title = f"Advance to Next Stage in {topic}"
        rec_reason = f"Outstanding performance ({pct}%)! You are ready to tackle practical projects and advanced concepts."
        priority = "Medium"

    cursor.execute("""
        INSERT INTO recommendations (student_id, title, category, priority, reason, action_link)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (student_id, rec_title, topic, priority, rec_reason, "Courses"))

    conn.commit()
    conn.close()

    try:
        dispatch_student_learning_event(
            student_id, "assessment_completed",
            f"Assessment completed: {topic}",
            f"Scored {score}/{total} ({pct}%).",
            send_email=True)
    except Exception:
        pass


def get_student_assessments(student_id: int):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT topic, score, total, percentage, weak_areas, feedback, taken_at,
               level, xp_earned, mastery_status
        FROM assessments WHERE student_id = ? ORDER BY taken_at DESC
    """, (student_id,))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "topic": r[0], "score": r[1], "total": r[2], "percentage": r[3],
        "weak_areas": r[4], "feedback": r[5], "taken_at": r[6],
        "level": r[7], "xp_earned": r[8], "mastery_status": r[9]
    } for r in rows]


def get_student_assessment_question_details(student_id: int):
    """Return stored question/answer payloads for one student's assessments.

    Read-only: lets insight features reconstruct per-question correctness
    (which concept each missed question belonged to) without new tables.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT topic, level, percentage, weak_areas, questions_json,
               answers_json, taken_at
        FROM assessments WHERE student_id = ? ORDER BY taken_at DESC
    """, (student_id,))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "topic": r[0], "level": r[1], "percentage": r[2],
        "weak_areas": r[3],
        "questions": json.loads(r[4] or "[]"),
        "answers": json.loads(r[5] or "[]"),
        "taken_at": r[6],
    } for r in rows]


def get_quiz_progress(student_id: int, topic: str):
    """Return one student's persistent progression for one quiz track."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT unlocked_level, mastery_status, seen_questions_json
        FROM quiz_progress
        WHERE student_id = ? AND topic = ?
    """, (student_id, topic))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return {
            "unlocked_level": 1,
            "unlocked_levels": [1],
            "mastery_status": "",
            "seen_questions": {},
        }

    unlocked_level = max(1, min(4, int(row[0])))
    return {
        "unlocked_level": unlocked_level,
        "unlocked_levels": list(range(1, unlocked_level + 1)),
        "mastery_status": row[1] or "",
        "seen_questions": json.loads(row[2] or "{}"),
    }


def save_diagnostic_quiz_attempt(
    student_id: int,
    topic: str,
    level: int,
    questions: list,
    answers: list,
    score: int,
    total: int,
    weak_areas: str,
    feedback: str,
    xp_earned: int,
    attempt_token: str,
    reset_question_cycle: bool = False,
):
    """Save quiz history, progression, recommendation, and XP in one idempotent transaction."""
    if not topic:
        raise ValueError("A quiz track is required.")
    if level not in (1, 2, 3, 4):
        raise ValueError("Quiz level must be between 1 and 4.")
    if total != 10 or len(questions) != total or len(answers) != total:
        raise ValueError("A diagnostic quiz attempt must contain exactly 10 answered questions.")
    if not 0 <= score <= total or xp_earned < 0:
        raise ValueError("Quiz score or XP award is outside the allowed range.")
    if not attempt_token:
        raise ValueError("An attempt token is required for idempotent quiz submission.")

    question_ids = [question["id"] for question in questions]
    if len(set(question_ids)) != total:
        raise ValueError("A quiz attempt cannot contain duplicate questions.")
    if any(
        not isinstance(answer, int)
        or answer < 0
        or answer >= len(question.get("options", []))
        for question, answer in zip(questions, answers)
    ):
        raise ValueError("Each selected answer must refer to an available option.")
    calculated_score = sum(
        answer == question.get("ans")
        for question, answer in zip(questions, answers)
    )
    if calculated_score != score:
        raise ValueError("Submitted score does not match the recorded answers.")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()

        cursor.execute(
            "SELECT id, streak_days FROM students WHERE id = ?",
            (student_id,),
        )
        student_row = cursor.fetchone()
        if not student_row:
            raise ValueError("The signed-in student record no longer exists.")

        cursor.execute(
            "SELECT id, student_id, topic, level, score, total, percentage, xp_earned, "
            "mastery_status, question_ids, answers_json "
            "FROM assessments WHERE attempt_token = ?",
            (attempt_token,),
        )
        existing_attempt = cursor.fetchone()
        if existing_attempt:
            if (
                existing_attempt[1] != student_id
                or existing_attempt[2] != topic
                or existing_attempt[3] != level
                or existing_attempt[4] != score
                or existing_attempt[5] != total
                or json.loads(existing_attempt[9] or "[]") != question_ids
                or json.loads(existing_attempt[10] or "[]") != answers
            ):
                raise ValueError("This attempt token has already been used for different quiz answers.")
            conn.rollback()
            return {
                "attempt_id": existing_attempt[0],
                "level": existing_attempt[3],
                "score": existing_attempt[4],
                "total": existing_attempt[5],
                "percentage": existing_attempt[6],
                "xp_earned": existing_attempt[7],
                "mastery_status": existing_attempt[8] or "",
                "duplicate": True,
            }

        expected_xp = (
            score * 30
            + int(score * 30 * (0.5 if (student_row[1] or 1) >= 3 else 0))
            + (25 if score == total else 0)
        )
        if xp_earned != expected_xp:
            raise ValueError("XP award does not match the quiz score and streak multiplier.")

        cursor.execute("""
            INSERT OR IGNORE INTO quiz_progress (student_id, topic)
            VALUES (?, ?)
        """, (student_id, topic))
        cursor.execute("""
            SELECT unlocked_level, mastery_status, seen_questions_json
            FROM quiz_progress
            WHERE student_id = ? AND topic = ?
        """, (student_id, topic))
        progress = cursor.fetchone()
        if level > progress[0]:
            raise ValueError("This level is locked. Qualify in the preceding level first.")

        percentage = round((score / total) * 100, 1)
        mastery_status = progress[1] or ""
        unlocked_level = progress[0]
        if score >= 9 and level < 4:
            unlocked_level = max(unlocked_level, level + 1)
        elif score >= 9 and level == 4:
            mastery_status = "Expert Mastery"

        seen_questions = json.loads(progress[2] or "{}")
        if reset_question_cycle:
            level_questions = set()
        else:
            level_questions = set(seen_questions.get(str(level), []))
        level_questions.update(question_ids)
        seen_questions[str(level)] = sorted(level_questions)

        cursor.execute("""
            INSERT INTO assessments (
                student_id, topic, score, total, percentage, weak_areas, feedback,
                level, question_ids, questions_json, answers_json, xp_earned,
                mastery_status, attempt_token
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            student_id,
            topic,
            score,
            total,
            percentage,
            weak_areas,
            feedback,
            level,
            json.dumps(question_ids),
            json.dumps(questions, ensure_ascii=False),
            json.dumps(answers),
            xp_earned,
            mastery_status if level == 4 and score >= 9 else "",
            attempt_token,
        ))
        attempt_id = cursor.lastrowid

        cursor.execute("""
            UPDATE quiz_progress
            SET unlocked_level = ?, mastery_status = ?, seen_questions_json = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE student_id = ? AND topic = ?
        """, (
            unlocked_level,
            mastery_status,
            json.dumps(seen_questions),
            student_id,
            topic,
        ))
        cursor.execute(
            "UPDATE students SET xp_points = xp_points + ? WHERE id = ?",
            (xp_earned, student_id),
        )

        if score <= 6:
            rec_title = f"Revise Level {level} Concepts in {topic}"
            rec_reason = (
                f"Your quiz score was {percentage}%. Review {weak_areas} before "
                "retrying this level."
            )
            priority = "High"
        elif score <= 8:
            rec_title = f"Practice Level {level} in {topic}"
            rec_reason = (
                f"Your quiz score was {percentage}%. Keep practicing {weak_areas} "
                "to qualify for the next level."
            )
            priority = "Medium"
        elif level == 4:
            rec_title = f"Expert Mastery Achieved in {topic}"
            rec_reason = "You scored at least 9/10 on the Expert level."
            priority = "Low"
        else:
            rec_title = f"Advance to Level {level + 1} in {topic}"
            rec_reason = (
                f"Your quiz score was {percentage}%. The next level is now unlocked."
            )
            priority = "Low"

        cursor.execute("""
            INSERT INTO recommendations (student_id, title, category, priority, reason, action_link)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (student_id, rec_title, topic, priority, rec_reason, "Courses"))
        badge_awarded = False
        if score == total:
            cursor.execute("""
                INSERT OR IGNORE INTO student_badges (
                    student_id, badge_key, badge_name, badge_icon, badge_desc
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                student_id,
                f"badge_quiz_{topic.lower().replace(' ', '_')[:8]}_l{level}",
                f"{topic} Level {level} Master",
                "💯",
                f"Scored a perfect 100% on {topic}, Level {level}.",
            ))
            badge_awarded = cursor.rowcount > 0
        conn.commit()
        try:
            dispatch_student_learning_event(
                student_id, "quiz_result",
                f"Quiz result: {topic} · Level {level}",
                f"Scored {score}/{total} ({percentage}%)"
                + (" — passed!" if score >= 9 else "")
                + (" Badge earned!" if badge_awarded else ""),
                send_email=True,
                event_key=f"diagnostic_attempt:{attempt_id}")
        except Exception:
            pass
        return {
            "attempt_id": attempt_id,
            "level": level,
            "score": score,
            "total": total,
            "percentage": percentage,
            "xp_earned": xp_earned,
            "unlocked_level": unlocked_level,
            "mastery_status": mastery_status,
            "qualified": score >= 9,
            "badge_awarded": badge_awarded,
            "duplicate": False,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_student_recommendations(student_id: int):
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT title, category, priority, reason, action_link, created_at
        FROM recommendations WHERE student_id = ? ORDER BY id DESC
    """, (student_id,))
    rows = cursor.fetchall()
    conn.close()
    # Dedupe by subject (category, falling back to title) keeping the latest
    # record per subject; historical rows are preserved, never deleted.
    seen = set()
    deduped = []
    for r in rows:
        key = (r[1] or "").strip().casefold() or (r[0] or "").strip().casefold()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(r)
        if len(deduped) >= 5:
            break
    return [{
        "title": r[0], "category": r[1], "priority": r[2], "reason": r[3],
        "action_link": r[4], "created_at": r[5]
    } for r in deduped]


# -------------------------------------------------------------
# CHAT PERSISTENCE & HISTORY
# -------------------------------------------------------------

def save_chat_message(student_id: int, role: str, content: str):
    """Saves a message in chat_history."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO chat_history (student_id, role, content)
        VALUES (?, ?, ?)
    """, (student_id, role, content))
    conn.commit()
    conn.close()


def get_chat_history(student_id: int, limit: int = 50):
    """Fetches chat messages in chronological order."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT role, content FROM chat_history
        WHERE student_id = ?
        ORDER BY id ASC
        LIMIT ?
    """, (student_id, limit))
    rows = cursor.fetchall()
    conn.close()
    return [{"role": r[0], "content": r[1]} for r in rows]


def clear_chat_history(student_id: int):
    """Clears saved chat history for a student."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM chat_history WHERE student_id = ?", (student_id,))
    conn.commit()
    conn.close()


# -------------------------------------------------------------
# PASSWORD MANAGEMENT & SECURITY
# -------------------------------------------------------------

def update_student_password(student_id: int, new_password: str) -> bool:
    """Updates password with SHA-256 hash."""
    conn = get_connection()
    cursor = conn.cursor()
    hashed = hash_password(new_password)
    cursor.execute("UPDATE students SET password = ? WHERE id = ?", (hashed, student_id))
    conn.commit()
    conn.close()
    return True


def reset_password_by_email(email: str, new_password: str) -> bool:
    """Resets password for an email address."""
    conn = get_connection()
    cursor = conn.cursor()
    clean_email = email.strip().lower()
    hashed = hash_password(new_password)
    cursor.execute("UPDATE students SET password = ? WHERE email = ?", (hashed, clean_email))
    success = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return success


# -------------------------------------------------------------
# PARENT PORTAL HELPERS
# -------------------------------------------------------------

def save_parent_note(student_id: int, parent_name: str, message: str) -> bool:
    """Saves an encouraging note from a parent to the student."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO parent_notes (student_id, parent_name, message)
        VALUES (?, ?, ?)
    """, (student_id, parent_name.strip(), message.strip()))
    conn.commit()
    conn.close()
    return True


def get_student_parent_notes(student_id: int):
    """Retrieves all parent notes for a student, newest first."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, parent_name, message, created_at
        FROM parent_notes
        WHERE student_id = ?
        ORDER BY created_at DESC
    """, (student_id,))
    rows = cursor.fetchall()
    conn.close()
    return [{"id": r[0], "parent_name": r[1], "message": r[2], "created_at": r[3]} for r in rows]


def get_latest_parent_note(student_id: int):
    """Retrieves the most recent parent note for displaying on student dashboard."""
    notes = get_student_parent_notes(student_id)
    return notes[0] if notes else None


def authenticate_parent(login_identifier: str, password: str):
    """
    Authenticates a parent via:
    1. Parent Email + Parent Password
    2. Linked Student Email + Parent Password
    Returns: (parent_dict, student_dict) or (None, None)
    """
    create_tables()
    clean_id = login_identifier.strip().lower()
    if is_login_locked(clean_id):
        return None, None
    conn = get_connection()
    cursor = conn.cursor()

    # Check 1: Direct parent email
    cursor.execute("""
        SELECT p.id, p.student_id, p.parent_name, p.parent_email, p.password, p.phone,
               s.name, s.email, s.goal, s.skill_level, s.streak_days, s.xp_points, s.avatar
        FROM parents p
        JOIN students s ON p.student_id = s.id
        WHERE LOWER(p.parent_email) = ?
    """, (clean_id,))
    row = cursor.fetchone()

    # Check 2: Login via child's email
    if not row:
        cursor.execute("""
            SELECT p.id, p.student_id, p.parent_name, p.parent_email, p.password, p.phone,
                   s.name, s.email, s.goal, s.skill_level, s.streak_days, s.xp_points, s.avatar
            FROM parents p
            JOIN students s ON p.student_id = s.id
            WHERE LOWER(s.email) = ?
        """, (clean_id,))
        row = cursor.fetchone()

    conn.close()

    if row and verify_password(password, row[4]):
        _upgrade_legacy_password_hash("parents", row[0], password, row[4])
        clear_failed_logins(clean_id)
        parent_dict = {
            "id": row[0],
            "student_id": row[1],
            "parent_name": row[2],
            "parent_email": row[3],
            "phone": row[5]
        }
        student_dict = {
            "id": row[1],
            "name": row[6],
            "email": row[7],
            "goal": row[8],
            "skill_level": row[9],
            "streak_days": row[10],
            "xp_points": row[11],
            "avatar": row[12]
        }
        return parent_dict, student_dict

    record_failed_login(clean_id)
    return None, None


def is_parent_authorized_for_student(parent_id: int, student_id: int) -> bool:
    """Confirm that the authenticated guardian still links to this student."""
    if type(parent_id) is not int or type(student_id) is not int:
        return False
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT 1 FROM parents WHERE id = ? AND student_id = ?",
            (parent_id, student_id),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def register_parent(
    parent_name: str,
    parent_email: str,
    password: str,
    authorized_student_id: int | None,
    phone: str = "",
):
    """Registers a guardian only for the student whose authenticated session authorized it."""
    if authorized_student_id is None:
        return False, "Sign in as the student to authorize a guardian account.", None
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT id, name, email FROM students WHERE id = ?",
        (authorized_student_id,),
    )
    student_row = cursor.fetchone()
    if not student_row:
        conn.close()
        return False, "The authorized student account could not be found.", None

    student_id = student_row[0]
    clean_parent_email = parent_email.strip().lower()

    # Check if parent email already registered
    cursor.execute("SELECT id FROM parents WHERE LOWER(parent_email) = ?", (clean_parent_email,))
    if cursor.fetchone():
        conn.close()
        return False, "This parent email is already registered. Please sign in instead.", None

    hashed = hash_password(password)
    cursor.execute("""
        INSERT INTO parents (student_id, parent_name, parent_email, password, phone)
        VALUES (?, ?, ?, ?, ?)
    """, (student_id, parent_name.strip(), clean_parent_email, hashed, phone.strip()))
    parent_id = cursor.lastrowid
    _insert_admin_notification(
        cursor, "parent_registered",
        f"New guardian registered: {parent_name.strip()}",
        f"{parent_name.strip()} ({clean_parent_email}) registered as a "
        f"guardian for {student_row[1]}.",
        actor_type="parent", actor_name=parent_name.strip(),
        related_student_id=student_id, related_parent_id=parent_id)
    conn.commit()

    cursor.execute("""
        SELECT p.id, p.student_id, p.parent_name, p.parent_email, p.phone,
               s.name, s.email, s.goal, s.skill_level, s.streak_days, s.xp_points, s.avatar
        FROM parents p
        JOIN students s ON p.student_id = s.id
        WHERE p.id = ?
    """, (parent_id,))
    row = cursor.fetchone()
    conn.close()

    parent_dict = {
        "id": row[0], "student_id": row[1], "parent_name": row[2],
        "parent_email": row[3], "phone": row[4]
    }
    student_dict = {
        "id": row[1], "name": row[5], "email": row[6],
        "goal": row[7], "skill_level": row[8], "streak_days": row[9],
        "xp_points": row[10], "avatar": row[11]
    }
    return True, "Parent account created and linked successfully!", (parent_dict, student_dict)


# -------------------------------------------------------------
# TEACHER AUTHENTICATION & MANAGEMENT
# -------------------------------------------------------------

def authenticate_teacher(email: str, password: str):
    """Authenticates teacher via email and password."""
    create_tables()
    clean_email = email.strip().lower()
    if is_login_locked(clean_email):
        return None
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, name, email, password, department, avatar, created_at,
               profession, specialization, experience_years
        FROM teachers WHERE LOWER(email) = ?
    """, (clean_email,))
    row = cursor.fetchone()
    conn.close()

    if row and verify_password(password, row[3]):
        _upgrade_legacy_password_hash("teachers", row[0], password, row[3])
        clear_failed_logins(clean_email)
        return {
            "id": row[0], "name": row[1], "email": row[2],
            "department": row[4], "avatar": row[5], "created_at": row[6],
            "profession": row[7], "specialization": row[8],
            "experience_years": row[9],
        }
    record_failed_login(clean_email)
    return None


def get_teacher_by_id(teacher_id: int):
    """Fetch a teacher profile by id (session restore; same shape as
    authenticate_teacher). Returns None when the account no longer exists."""
    if type(teacher_id) is not int:
        return None
    conn = get_connection()
    try:
        row = conn.execute("""
            SELECT id, name, email, department, avatar, created_at,
                   profession, specialization, experience_years
            FROM teachers WHERE id = ?
        """, (teacher_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "id": row[0], "name": row[1], "email": row[2],
        "department": row[3], "avatar": row[4], "created_at": row[5],
        "profession": row[6], "specialization": row[7],
        "experience_years": row[8],
    }


def get_parent_session_by_id(parent_id: int):
    """Fetch (parent_dict, student_dict) for session restore — same shapes as
    authenticate_parent. Returns (None, None) if the link no longer exists."""
    if type(parent_id) is not int:
        return None, None
    conn = get_connection()
    try:
        row = conn.execute("""
            SELECT p.id, p.student_id, p.parent_name, p.parent_email, p.phone,
                   s.name, s.email, s.goal, s.skill_level, s.streak_days,
                   s.xp_points, s.avatar
            FROM parents p
            JOIN students s ON p.student_id = s.id
            WHERE p.id = ?
        """, (parent_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return None, None
    parent_dict = {
        "id": row[0], "student_id": row[1], "parent_name": row[2],
        "parent_email": row[3], "phone": row[4],
    }
    student_dict = {
        "id": row[1], "name": row[5], "email": row[6], "goal": row[7],
        "skill_level": row[8], "streak_days": row[9], "xp_points": row[10],
        "avatar": row[11],
    }
    return parent_dict, student_dict


def register_teacher(
    name: str,
    email: str,
    password: str,
    department: str = "AI & Machine Learning",
    profession: str = "",
    specialization: str = "",
    experience_years: int | None = None,
):
    """Registers a new educator / instructor account."""
    clean_name = (name or "").strip()
    clean_email = (email or "").strip().lower()
    if not clean_name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean_email):
        return False, "Enter a valid name and email address."
    if not password or len(password) < 6:
        return False, "Password must contain at least six characters."
    if experience_years is not None and (
        type(experience_years) is not int or experience_years < 0
    ):
        return False, "Experience must be a non-negative number of years."
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT id FROM teachers WHERE LOWER(email) = ?", (clean_email,))
    if cursor.fetchone():
        conn.close()
        return False, "An educator account with this email already exists."

    hashed = hash_password(password)
    cursor.execute("""
        INSERT INTO teachers (
            name, email, password, department, profession, specialization, experience_years
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        clean_name, clean_email, hashed, (department or "").strip(),
        (profession or "").strip(), (specialization or "").strip(), experience_years,
    ))
    conn.commit()
    conn.close()
    return True, "Teacher account created successfully!"


# -------------------------------------------------------------
# ASSIGNMENTS & GRADING
# -------------------------------------------------------------

def get_all_assignments(teacher_id: int):
    """Fetch assignments for courses owned by or granted to one teacher."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.id, a.teacher_id, a.course_id, a.topic_id, a.title, a.description,
               a.starter_code, a.due_date, a.max_xp, a.created_at,
               c.title as course_title, t.name as teacher_name
        FROM assignments a
        LEFT JOIN courses c ON a.course_id = c.id
        LEFT JOIN teachers t ON a.teacher_id = t.id
        WHERE (
            (
                c.teacher_id = ?
                AND (
                    c.course_type != 'academic'
                    OR EXISTS (
                        SELECT 1 FROM teacher_program_permissions p
                        WHERE p.teacher_id = ? AND p.program_code = c.program_code
                    )
                )
            )
            OR EXISTS (
                SELECT 1 FROM teacher_course_permissions permission
                WHERE permission.teacher_id = ? AND permission.course_id = c.id
            )
        )
          AND c.is_active = 1
          AND c.publication_status = 'published'
        ORDER BY a.id DESC
    """, (teacher_id, teacher_id, teacher_id))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "teacher_id": r[1], "course_id": r[2], "topic_id": r[3],
        "title": r[4], "description": r[5], "starter_code": r[6],
        "due_date": r[7], "max_xp": r[8], "created_at": r[9],
        "course_title": r[10], "teacher_name": r[11]
    } for r in rows]


def get_assignments_with_submission_status(student_id: int):
    """Fetches assignments alongside a student's submission status."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.id, a.title, a.description, a.starter_code, a.due_date, a.max_xp,
               a.topic_id, topic.title, c.title as course_title, t.name as teacher_name,
               s.submission_status, s.score_xp, s.teacher_feedback, s.submission_text,
               s.submitted_at, a.subject_course, a.chapter_topic, a.problem_statement,
               a.detailed_instructions, a.requirements, a.input_dataset,
               a.expected_output, a.programming_language, a.max_marks,
               a.created_at, a.late_submissions_enabled
        FROM assignments a
        LEFT JOIN courses c ON a.course_id = c.id
        LEFT JOIN teachers t ON a.teacher_id = t.id
        LEFT JOIN course_topics topic ON topic.id = a.topic_id
        LEFT JOIN enrollments e ON e.course_id = a.course_id AND e.student_id = ?
        LEFT JOIN submissions s ON a.id = s.assignment_id AND s.student_id = ?
        WHERE c.is_active = 1 AND c.publication_status = 'published'
          AND (
              EXISTS (
                  SELECT 1 FROM assignment_targets t
                  WHERE t.assignment_id = a.id AND t.student_id = ?
              )
              OR (
                  NOT EXISTS (
                      SELECT 1 FROM assignment_targets t2
                      WHERE t2.assignment_id = a.id
                  )
                  AND e.id IS NOT NULL
              )
          )
        ORDER BY a.id DESC
    """, (student_id, student_id, student_id))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "title": r[1], "description": r[2], "starter_code": r[3],
        "due_date": r[4], "max_xp": r[5], "topic_id": r[6],
        "topic_title": r[7], "course_title": r[8], "teacher_name": r[9],
        "status": r[10] or "Pending Submission", "score_xp": r[11] or 0,
        "teacher_feedback": r[12] or "", "submission_text": r[13] or "",
        "submitted_at": r[14],
        "subject_course": r[15], "chapter_topic": r[16],
        "problem_statement": r[17] or "", "detailed_instructions": r[18] or "",
        "requirements": r[19] or "", "input_dataset": r[20] or "",
        "expected_output": r[21] or "", "programming_language": r[22] or "Python",
        "max_marks": r[23] if r[23] is not None else 100,
        "created_at": r[24], "late_submissions_enabled": bool(r[25]),
    } for r in rows]


def create_assignment(
    teacher_id: int,
    course_id: int,
    title: str,
    description: str,
    starter_code: str = "",
    due_date: str = "",
    max_xp: int = 100,
    topic_id: int | None = None,
    *,
    subject_course: str | None = None,
    chapter_topic: str | None = None,
    problem_statement: str | None = None,
    detailed_instructions: str | None = None,
    requirements: str | None = None,
    input_dataset: str | None = None,
    expected_output: str | None = None,
    programming_language: str = "Python",
    max_marks: int = 100,
    teacher_name: str = "",
    late_submissions_enabled: int = 0,
    target_student_ids: list[int] | None = None,
):
    """Create an assignment only for an accessible course.

    When target_student_ids is provided, the assignment is delivered only to
    those students; otherwise every student enrolled in the course receives it.
    """
    clean_title = (title or "").strip()
    clean_description = (description or "").strip()
    if not clean_title or not clean_description or not (due_date or "").strip():
        raise ValueError("Assignment title, description, and due date are required.")
    if type(max_xp) is not int or max_xp < 1:
        raise ValueError("Maximum XP must be a positive whole number.")
    if type(max_marks) is not int or max_marks < 1:
        raise ValueError("Maximum marks must be a positive whole number.")
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT course_type, program_code, teacher_id, is_active,
                   publication_status, title
            FROM courses WHERE id = ?
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise ValueError("The course does not exist.")
        if not course[3]:
            raise ValueError("Restore the archived course before creating assignments.")
        if course[4] != "published":
            raise ValueError("Publish the course before creating student assignments.")
        _assert_teacher_can_manage_course(
            cursor, teacher_id, course[1], course_id
        )
        clean_subject = (subject_course or "").strip() or (course[5] or "").strip()
        clean_problem = (problem_statement or "").strip() or clean_description
        clean_teacher = (teacher_name or "").strip()
        if not clean_teacher:
            cursor.execute(
                "SELECT name FROM teachers WHERE id = ?", (teacher_id,)
            )
            teacher_row = cursor.fetchone()
            clean_teacher = (teacher_row[0] if teacher_row else "") or ""
        clean_chapter = (chapter_topic or "").strip() or None
        if topic_id is not None:
            cursor.execute("""
                SELECT t.title
                FROM course_topics t
                JOIN course_chapters ch ON ch.id = t.chapter_id
                WHERE t.id = ? AND ch.course_id = ? AND t.is_active = 1 AND ch.is_active = 1
            """, (topic_id, course_id))
            topic_row = cursor.fetchone()
            if not topic_row:
                raise ValueError("The selected topic does not belong to this course.")
            if clean_chapter is None:
                clean_chapter = (topic_row[0] or "").strip() or None
        cursor.execute("""
            INSERT INTO assignments (
                teacher_id, course_id, topic_id, title, description,
                subject_course, chapter_topic, starter_code,
                problem_statement, detailed_instructions, requirements,
                input_dataset, expected_output, programming_language, max_marks,
                max_xp, teacher_name, due_date, created_at,
                late_submissions_enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?)
        """, (
            teacher_id, course_id, topic_id, clean_title, clean_description,
            clean_subject, clean_chapter, (starter_code or "").strip(),
            clean_problem, (detailed_instructions or "").strip() or None,
            (requirements or "").strip() or None,
            (input_dataset or "").strip() or None, (expected_output or "").strip(),
            (programming_language or "Python").strip(), max_marks, max_xp,
            clean_teacher, (due_date or "").strip(),
            1 if late_submissions_enabled else 0,
        ))
        assign_id = cursor.lastrowid

        targets = []
        for raw_sid in (target_student_ids or []):
            try:
                sid = int(raw_sid)
            except (TypeError, ValueError):
                continue
            if sid > 0 and sid not in targets:
                targets.append(sid)
        if targets:
            placeholders = ",".join("?" for _ in targets)
            valid_rows = cursor.execute(
                f"SELECT id FROM students WHERE id IN ({placeholders})",
                targets,
            ).fetchall()
            valid_ids = {int(r[0]) for r in valid_rows}
            for sid in targets:
                if sid not in valid_ids:
                    raise ValueError(f"Target student #{sid} does not exist.")
                cursor.execute(
                    "INSERT OR IGNORE INTO assignment_targets (assignment_id, student_id) "
                    "VALUES (?, ?)",
                    (assign_id, sid),
                )
        # Notify recipients: explicit targets, else all course enrollees.
        if targets:
            recipient_ids = targets
        else:
            recipient_ids = [
                int(r[0]) for r in cursor.execute(
                    "SELECT student_id FROM enrollments WHERE course_id = ?",
                    (course_id,),
                ).fetchall()
            ]
        notif_title = f"New Assignment: {clean_title}"
        notif_message = (
            f"{clean_teacher or 'Your instructor'} published \"{clean_title}\" "
            f"for {course[5] or 'your course'} — due {(due_date or '').strip()}."
        )
        for sid in recipient_ids:
            _insert_notification(
                cursor, sid, "assignment_published", notif_title,
                notif_message, related_assignment_id=assign_id)
            _fanout_parent_notifications(
                cursor, sid, "assignment_published", notif_title,
                notif_message, related_assignment_id=assign_id)
        _insert_admin_notification(
            cursor, "assignment_published",
            f"Assignment published: {clean_title}",
            f"{clean_teacher or 'A teacher'} published \"{clean_title}\" "
            f"for {course[5] or 'a course'} to {len(recipient_ids)} student(s).",
            actor_type="teacher", actor_name=clean_teacher or "",
            related_assignment_id=assign_id)
        conn.commit()
        return assign_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def submit_student_assignment(assignment_id: int, student_id: int, submission_text: str):
    """Submits solution code/text for an assignment and awards baseline +25 XP."""
    clean_text = (submission_text or "").strip()
    if not clean_text:
        raise ValueError("Submission text cannot be empty.")
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 1 FROM assignments a
            JOIN courses c ON c.id = a.course_id
            WHERE a.id = ? AND c.is_active = 1
              AND c.publication_status = 'published'
              AND (
                  EXISTS (
                      SELECT 1 FROM assignment_targets t
                      WHERE t.assignment_id = a.id AND t.student_id = ?
                  )
                  OR (
                      NOT EXISTS (
                          SELECT 1 FROM assignment_targets t2
                          WHERE t2.assignment_id = a.id
                      )
                      AND EXISTS (
                          SELECT 1 FROM enrollments e
                          WHERE e.course_id = a.course_id AND e.student_id = ?
                      )
                  )
              )
        """, (assignment_id, student_id, student_id))
        if not cursor.fetchone():
            raise PermissionError("You are not a recipient of this assignment.")
        cursor.execute("""
            SELECT id, submission_status FROM submissions
            WHERE assignment_id = ? AND student_id = ?
        """, (assignment_id, student_id))
        existing = cursor.fetchone()
        if existing and existing[1] in ("Graded", "Evaluated"):
            raise PermissionError(
                "This assignment has already been graded and can no longer be resubmitted."
            )
        cursor.execute("""
            INSERT INTO submissions (assignment_id, student_id, submission_text, submission_status, score_xp)
            VALUES (?, ?, ?, 'Submitted', 25)
            ON CONFLICT(assignment_id, student_id) DO UPDATE SET
                submission_text = excluded.submission_text,
                submitted_at = CURRENT_TIMESTAMP,
                submission_status = 'Submitted'
        """, (assignment_id, student_id, clean_text))
        if not existing:
            cursor.execute(
                "UPDATE students SET xp_points = xp_points + 25 WHERE id = ?",
                (student_id,),
            )
            # Notify the assignment creator (first submission only).
            cursor.execute("""
                SELECT a.teacher_id, a.title, c.title, s.name
                FROM assignments a
                JOIN courses c ON c.id = a.course_id
                JOIN students s ON s.id = ?
                WHERE a.id = ?
            """, (student_id, assignment_id))
            info = cursor.fetchone()
            cursor.execute("""
                SELECT id FROM submissions
                WHERE assignment_id = ? AND student_id = ?
            """, (assignment_id, student_id))
            sub_row = cursor.fetchone()
            if info and info[0] and sub_row:
                _insert_teacher_notification(
                    cursor, info[0], "assignment_submitted",
                    f"New submission: {info[1]}",
                    f"{info[3]} submitted \"{info[1]}\" for {info[2]}.",
                    related_assignment_id=assignment_id,
                    related_submission_id=sub_row[0])
                _fanout_parent_notifications(
                    cursor, student_id, "assignment_submitted",
                    f"{info[3]} submitted an assignment",
                    f"{info[3]} submitted \"{info[1]}\" for {info[2]}.",
                    related_assignment_id=assignment_id)
                _insert_admin_notification(
                    cursor, "assignment_submitted",
                    f"Assignment submitted: {info[1]}",
                    f"{info[3]} submitted \"{info[1]}\" for {info[2]}.",
                    actor_type="student", actor_name=info[3],
                    related_student_id=student_id,
                    related_assignment_id=assignment_id,
                    related_submission_id=sub_row[0])
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_assignment_submissions(assignment_id: int, teacher_id: int):
    """Retrieves all student submissions for a given assignment."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.course_id, c.course_type, c.program_code
            FROM assignments a JOIN courses c ON c.id = a.course_id
            WHERE a.id = ?
        """, (assignment_id,))
        assignment = cursor.fetchone()
        if not assignment:
            raise PermissionError("The teacher cannot review this assignment.")
        _assert_teacher_can_manage_course(
            cursor, teacher_id, assignment[2], assignment[0]
        )
        cursor.execute("""
            SELECT sub.id, sub.assignment_id, sub.student_id, sub.submission_text,
                   sub.submission_status, sub.score_xp, sub.teacher_feedback, sub.submitted_at, sub.graded_at,
                   s.name as student_name, s.email as student_email, s.avatar as student_avatar
            FROM submissions sub
            JOIN students s ON sub.student_id = s.id
            WHERE sub.assignment_id = ?
            ORDER BY sub.submitted_at DESC
        """, (assignment_id,))
        rows = cursor.fetchall()
    finally:
        conn.close()
    return [{
        "id": r[0], "assignment_id": r[1], "student_id": r[2], "submission_text": r[3],
        "status": r[4], "score_xp": r[5], "teacher_feedback": r[6], "submitted_at": r[7],
        "graded_at": r[8], "student_name": r[9], "student_email": r[10], "student_avatar": r[11]
    } for r in rows]


def get_assignment_roster(assignment_id: int, teacher_id: int):
    """List students enrolled in the assignment's course with their submission status."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.course_id, c.course_type, c.program_code
            FROM assignments a JOIN courses c ON c.id = a.course_id
            WHERE a.id = ?
        """, (assignment_id,))
        assignment = cursor.fetchone()
        if not assignment:
            raise PermissionError("The teacher cannot review this assignment.")
        _assert_teacher_can_manage_course(
            cursor, teacher_id, assignment[2], assignment[0]
        )
        cursor.execute("""
            SELECT s.id, s.name, s.email, s.avatar,
                   sub.submission_status, sub.score_xp,
                   sub.submitted_at, sub.graded_at
            FROM students s
            LEFT JOIN submissions sub
                   ON sub.assignment_id = ? AND sub.student_id = s.id
            WHERE s.id IN (
                      SELECT student_id FROM assignment_targets
                      WHERE assignment_id = ?
                  )
               OR (
                      NOT EXISTS (
                          SELECT 1 FROM assignment_targets
                          WHERE assignment_id = ?
                      )
                      AND s.id IN (
                          SELECT student_id FROM enrollments
                          WHERE course_id = ?
                      )
                  )
            ORDER BY s.name
        """, (assignment_id, assignment_id, assignment_id, assignment[0]))
        rows = cursor.fetchall()
    finally:
        conn.close()
    return [{
        "student_id": r[0], "student_name": r[1], "student_email": r[2],
        "student_avatar": r[3], "status": r[4] or "Pending Submission",
        "score_xp": r[5] or 0, "submitted_at": r[6], "graded_at": r[7],
    } for r in rows]


def get_assignment_targets(assignment_id: int, teacher_id: int):
    """Return the individually targeted students for an assignment.

    An empty list means the assignment is course-wide (all enrolled students).
    """
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.course_id, c.course_type, c.program_code
            FROM assignments a JOIN courses c ON c.id = a.course_id
            WHERE a.id = ?
        """, (assignment_id,))
        assignment = cursor.fetchone()
        if not assignment:
            raise PermissionError("The teacher cannot review this assignment.")
        _assert_teacher_can_manage_course(
            cursor, teacher_id, assignment[2], assignment[0]
        )
        cursor.execute("""
            SELECT s.id, s.name, s.email
            FROM assignment_targets t
            JOIN students s ON s.id = t.student_id
            WHERE t.assignment_id = ?
            ORDER BY s.name
        """, (assignment_id,))
        rows = cursor.fetchall()
    finally:
        conn.close()
    return [
        {"student_id": r[0], "student_name": r[1], "student_email": r[2]}
        for r in rows
    ]


def get_course_enrolled_students(teacher_id: int, course_id: int):
    """Students enrolled in a course managed by the teacher (assignment targeting)."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.course_type, c.program_code
            FROM courses c WHERE c.id = ?
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise PermissionError("The course does not exist.")
        _assert_teacher_can_manage_course(
            cursor, teacher_id, course[1], course_id
        )
        cursor.execute("""
            SELECT s.id, s.name, s.email, s.avatar
            FROM enrollments e
            JOIN students s ON s.id = e.student_id
            WHERE e.course_id = ?
            ORDER BY s.name
        """, (course_id,))
        rows = cursor.fetchall()
    finally:
        conn.close()
    return [
        {
            "student_id": r[0], "student_name": r[1],
            "student_email": r[2], "student_avatar": r[3],
        }
        for r in rows
    ]


def grade_student_submission(
    submission_id: int,
    teacher_id: int,
    score_xp: int,
    feedback: str,
):
    """Grades a student submission and awards additional XP points to the student."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT sub.student_id, sub.score_xp, a.course_id, c.course_type,
                   c.program_code, a.id, a.title, st.name
            FROM submissions sub
            JOIN assignments a ON a.id = sub.assignment_id
            JOIN courses c ON c.id = a.course_id
            JOIN students st ON st.id = sub.student_id
            WHERE sub.id = ?
        """, (submission_id,))
        sub_row = cursor.fetchone()
        if not sub_row:
            raise PermissionError("The teacher cannot grade this submission.")
        student_id, prev_xp, course_id, course_type, program = sub_row[:5]
        assignment_id, assignment_title, student_name = (
            sub_row[5], sub_row[6], sub_row[7])
        _assert_teacher_can_manage_course(
            cursor, teacher_id, program, course_id
        )
        if type(score_xp) is not int or score_xp < 0:
            raise ValueError("The awarded XP must be a non-negative whole number.")
        cursor.execute(
            "SELECT max_xp FROM assignments WHERE id = "
            "(SELECT assignment_id FROM submissions WHERE id = ?)",
            (submission_id,),
        )
        max_xp = cursor.fetchone()[0]
        if score_xp > max_xp:
            raise ValueError("The awarded XP cannot exceed the assignment maximum.")
        additional_xp = max(0, score_xp - prev_xp)
        cursor.execute("""
            UPDATE submissions
            SET submission_status = 'Graded', score_xp = ?, teacher_feedback = ?,
                graded_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (score_xp, (feedback or "").strip(), submission_id))
        if additional_xp > 0:
            cursor.execute(
                "UPDATE students SET xp_points = xp_points + ? WHERE id = ?",
                (additional_xp, student_id),
            )
        fb = (feedback or "").strip()
        graded_title = f"Assignment graded: {assignment_title}"
        graded_message = (
            f"Your submission scored {score_xp}/{max_xp} XP."
            + (f" Feedback: {fb[:300]}" if fb else ""))
        # Manual grading always notifies — each deliberate grade action is
        # a distinct update (re-grade semantics preserved).
        cursor.execute(
            "SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        _t = cursor.fetchone()
        teacher_name = _t[0] if _t else ""
        _insert_notification(
            cursor, student_id, "assignment_graded",
            graded_title, graded_message,
            related_assignment_id=assignment_id,
            related_submission_id=submission_id)
        _fanout_parent_notifications(
            cursor, student_id, "assignment_graded",
            graded_title, graded_message,
            related_assignment_id=assignment_id)
        _insert_admin_notification(
            cursor, "assignment_graded", graded_title,
            f"{student_name}'s submission for \"{assignment_title}\" "
            f"was graded: {score_xp}/{max_xp} XP.",
            actor_type="teacher", actor_name=teacher_name,
            related_student_id=student_id,
            related_assignment_id=assignment_id,
            related_submission_id=submission_id)
        conn.commit()
        try:
            from utils.notification_dispatch import notify_parents_post_commit
            notify_parents_post_commit(
                student_id, "assignment_graded", graded_title, graded_message)
        except Exception:
            pass
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# TEACHER ROSTER & STUDENT OVERVIEW
# -------------------------------------------------------------

def get_all_students_full_roster(teacher_id: int):
    """Return only students enrolled in courses managed by this teacher."""
    create_tables()
    conn = get_connection()
    try:
        rows = conn.execute("""
            WITH accessible_courses AS (
                SELECT c.id
                FROM courses c
                WHERE (
                    (
                        c.teacher_id = ?
                        AND (
                            c.course_type != 'academic'
                            OR EXISTS (
                                SELECT 1 FROM teacher_program_permissions p
                                WHERE p.teacher_id = ? AND p.program_code = c.program_code
                            )
                        )
                    )
                    OR EXISTS (
                        SELECT 1 FROM teacher_course_permissions permission
                        WHERE permission.teacher_id = ? AND permission.course_id = c.id
                    )
                )
            )
            SELECT s.id, s.name, s.email, s.goal, s.skill_level, s.streak_days,
                   s.xp_points, s.avatar, s.created_at,
                   (SELECT COUNT(DISTINCT e.course_id)
                    FROM enrollments e JOIN accessible_courses ac ON ac.id = e.course_id
                    WHERE e.student_id = s.id),
                   (SELECT COUNT(DISTINCT attempt.id)
                    FROM topic_quiz_attempts attempt
                    JOIN topic_quizzes q ON q.id = attempt.quiz_id
                    JOIN course_topics topic ON topic.id = q.topic_id
                    JOIN course_chapters ch ON ch.id = topic.chapter_id
                    JOIN accessible_courses ac ON ac.id = ch.course_id
                    WHERE attempt.student_id = s.id),
                   (SELECT AVG(attempt.percentage)
                    FROM topic_quiz_attempts attempt
                    JOIN topic_quizzes q ON q.id = attempt.quiz_id
                    JOIN course_topics topic ON topic.id = q.topic_id
                    JOIN course_chapters ch ON ch.id = topic.chapter_id
                    JOIN accessible_courses ac ON ac.id = ch.course_id
                    WHERE attempt.student_id = s.id),
                   (SELECT COUNT(DISTINCT sub.id)
                    FROM submissions sub
                    JOIN assignments a ON a.id = sub.assignment_id
                    JOIN accessible_courses ac ON ac.id = a.course_id
                    WHERE sub.student_id = s.id)
            FROM students s
            WHERE EXISTS (
                SELECT 1
                FROM enrollments e
                JOIN accessible_courses ac ON ac.id = e.course_id
                WHERE e.student_id = s.id
            )
            ORDER BY s.xp_points DESC
        """, (teacher_id, teacher_id, teacher_id)).fetchall()
    finally:
        conn.close()
    return [{
        "id": r[0], "name": r[1], "email": r[2], "goal": r[3],
        "skill_level": r[4], "streak_days": r[5], "xp_points": r[6],
        "avatar": r[7], "created_at": r[8], "enrolled_count": r[9] or 0,
        "quiz_count": r[10] or 0, "avg_score": round(r[11] or 0.0, 1),
        "submission_count": r[12] or 0
    } for r in rows]


def get_teacher_faculty_student_summary(teacher_id: int):
    """Faculty-wise and course-wise visibility for students enrolled in the
    courses managed by this teacher.

    Returns aggregate counts plus per-student rows scoped to the teacher's
    accessible courses. Student email addresses are intentionally excluded.
    """
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.title, c.course_type, c.category
            FROM courses c
            WHERE (
                (
                    c.teacher_id = ?
                    AND (
                        c.course_type != 'academic'
                        OR EXISTS (
                            SELECT 1 FROM teacher_program_permissions p
                            WHERE p.teacher_id = c.teacher_id
                              AND p.program_code = c.program_code
                        )
                    )
                )
                OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = c.id
                )
            )
            ORDER BY c.id
        """, (teacher_id, teacher_id))
        course_rows = cursor.fetchall()
        course_ids = [r[0] for r in course_rows]
        if not course_ids:
            return {"faculty_counts": [], "course_counts": [], "students": []}
        placeholders = ",".join("?" for _ in course_ids)

        cursor.execute(f"""
            SELECT e.student_id, e.course_id, s.name, s.avatar,
                   p.program_code, p.learner_category
            FROM enrollments e
            JOIN students s ON s.id = e.student_id
            LEFT JOIN student_academic_profiles p ON p.student_id = s.id
            WHERE e.course_id IN ({placeholders})
        """, course_ids)
        enroll_rows = cursor.fetchall()

        progress = {}
        for sid, cid, pct in _iter_enrollment_progress(cursor, course_ids):
            progress[(sid, cid)] = pct

        cursor.execute(f"""
            SELECT sub.student_id, COUNT(*)
            FROM submissions sub
            JOIN assignments a ON a.id = sub.assignment_id
            WHERE a.course_id IN ({placeholders})
            GROUP BY sub.student_id
        """, course_ids)
        sub_counts = {r[0]: r[1] for r in cursor.fetchall()}
    finally:
        conn.close()

    def faculty_label(program_code, learner_category):
        if program_code:
            return str(program_code)
        if learner_category == "external_learner":
            return "External Learner"
        return "General / Not specified"

    course_titles = {r[0]: (r[1], r[2], r[3]) for r in course_rows}
    students = {}
    faculty_students = {}
    course_students = {cid: 0 for cid in course_ids}

    for sid, cid, name, avatar, program_code, learner_category in enroll_rows:
        faculty = faculty_label(program_code, learner_category)
        course_students[cid] = course_students.get(cid, 0) + 1
        faculty_students.setdefault(faculty, set()).add(sid)
        rec = students.setdefault(sid, {
            "student_id": sid,
            "name": name,
            "avatar": avatar or "🎓",
            "faculty": faculty,
            "courses": [],
            "progress_values": [],
            "submission_count": sub_counts.get(sid, 0),
        })
        title, ctype, category = course_titles[cid]
        rec["courses"].append(title)
        pct = progress.get((sid, cid))
        if pct is not None:
            rec["progress_values"].append(pct)

    student_rows = []
    for rec in students.values():
        pcts = rec.pop("progress_values")
        student_rows.append({
            **rec,
            "courses_enrolled": len(rec["courses"]),
            "courses": ", ".join(rec["courses"]),
            "avg_progress_pct": round(sum(pcts) / len(pcts), 1) if pcts else 0,
        })
    student_rows.sort(key=lambda r: (-r["avg_progress_pct"], r["name"]))

    faculty_counts = [
        {"faculty": f, "students": len(sids)}
        for f, sids in sorted(
            faculty_students.items(), key=lambda kv: (-len(kv[1]), kv[0])
        )
    ]
    course_counts = [
        {
            "course_id": cid,
            "title": course_titles[cid][0],
            "course_type": course_titles[cid][1],
            "category": course_titles[cid][2],
            "students": course_students.get(cid, 0),
        }
        for cid in course_ids
    ]
    return {
        "faculty_counts": faculty_counts,
        "course_counts": course_counts,
        "students": student_rows,
    }


def get_teacher_institution_student_overview(teacher_id: int):
    """Institution-wide student directory for the Teacher Portal.

    Returns ALL registered students grouped by faculty, plus subject-wise
    (course) enrollment counts across every course — not just the teacher's
    managed courses. Read-only and privacy-safe: exposes only name, avatar
    and faculty label. No emails, XP, progress, submissions or any other
    private student data. Counts reflect live data, so they update
    automatically as students register or enroll.
    """
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT s.id, s.name, s.avatar,
                   p.program_code, p.learner_category
            FROM students s
            LEFT JOIN student_academic_profiles p ON p.student_id = s.id
            ORDER BY s.name
        """)
        student_rows = cursor.fetchall()

        cursor.execute("""
            SELECT c.id, c.title, c.course_type, c.category,
                   COUNT(DISTINCT e.student_id)
            FROM courses c
            LEFT JOIN enrollments e ON e.course_id = c.id
            GROUP BY c.id
            ORDER BY COUNT(DISTINCT e.student_id) DESC, c.title
        """)
        course_rows = cursor.fetchall()
    finally:
        conn.close()

    def faculty_label(program_code, learner_category):
        if program_code:
            return str(program_code)
        if learner_category == "external_learner":
            return "External Learner"
        return "General / Not specified"

    faculty_counts = {}
    students = []
    for sid, name, avatar, program_code, learner_category in student_rows:
        faculty = faculty_label(program_code, learner_category)
        faculty_counts[faculty] = faculty_counts.get(faculty, 0) + 1
        students.append({
            "student_id": sid,
            "name": name,
            "avatar": avatar or "🎓",
            "faculty": faculty,
        })

    return {
        "total_students": len(students),
        "faculty_counts": [
            {"faculty": f, "students": n}
            for f, n in sorted(
                faculty_counts.items(), key=lambda kv: (-kv[1], kv[0])
            )
        ],
        "subject_counts": [
            {
                "course_id": cid,
                "title": title,
                "course_type": ctype,
                "category": category,
                "students": cnt,
            }
            for cid, title, ctype, category, cnt in course_rows
        ],
        "programs": get_academic_programs(),
        "students": students,
    }


# -------------------------------------------------------------
# GAMIFICATION & LEADERBOARD
# -------------------------------------------------------------

def _leaderboard_pseudonym(student_id: int) -> str:
    """Deterministic privacy-preserving display name for leaderboard rows."""
    digest = hashlib.sha256(f"learnai-lb:{student_id}".encode()).hexdigest()[:8].upper()
    return f"Learner-{digest}"


def get_platform_leaderboard(limit: int = 10, viewer_id: int | None = None):
    """Fetches top students ranked by XP points and streak.

    Privacy: returns only gamification fields. Real names, emails, goals,
    skill levels, quiz averages and internal student ids are never exposed.
    ``viewer_id`` marks the caller's own row with ``is_me`` so the UI can
    highlight it without learning other students' ids.
    """
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT s.id, s.avatar, s.streak_days, s.xp_points
        FROM students s
        ORDER BY s.xp_points DESC, s.streak_days DESC
        LIMIT ?
    """, (limit,))
    rows = cursor.fetchall()
    conn.close()

    tier_ranks = ["🥇 1st Place", "🥈 2nd Place", "🥉 3rd Place"]
    results = []
    for rank, r in enumerate(rows, 1):
        tier = "Novice Apprentice"
        xp = r[3] or 0
        if xp >= 1000:
            tier = "👑 LLM Grandmaster"
        elif xp >= 500:
            tier = "🧠 Neural Architect"
        elif xp >= 200:
            tier = "⚡ Algorithmic Explorer"
        else:
            tier = "🌱 AI Apprentice"

        results.append({
            "rank": rank,
            "rank_label": tier_ranks[rank - 1] if rank <= 3 else f"#{rank}",
            "name": _leaderboard_pseudonym(r[0]),
            "avatar": r[1] or "🎓",
            "streak_days": r[2] or 0,
            "xp_points": xp,
            "tier": tier,
            "is_me": viewer_id is not None and r[0] == viewer_id,
        })
    return results


def get_student_badges(student_id: int):
    """Retrieves all badges unlocked by a student."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, badge_key, badge_name, badge_icon, badge_desc, earned_at
        FROM student_badges
        WHERE student_id = ?
        ORDER BY earned_at DESC
    """, (student_id,))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "badge_key": r[1], "badge_name": r[2],
        "badge_icon": r[3], "badge_desc": r[4], "earned_at": r[5]
    } for r in rows]


def award_student_badge(student_id: int, badge_key: str, badge_name: str, badge_icon: str, badge_desc: str):
    """Awards a gamification badge to a student if not already earned."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR IGNORE INTO student_badges (student_id, badge_key, badge_name, badge_icon, badge_desc)
        VALUES (?, ?, ?, ?, ?)
    """, (student_id, badge_key, badge_name, badge_icon, badge_desc))
    inserted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    if inserted:
        try:
            dispatch_student_learning_event(
                student_id, "badge_earned",
                f"Badge earned: {badge_name}",
                f"{badge_name} — {badge_desc}",
                send_email=True)
        except Exception:
            pass


# -------------------------------------------------------------
# CERTIFICATE CREDENTIALS & MASTERY
# -------------------------------------------------------------

def _certificate_approval_row(cursor, student_id: int, course_id: int):
    try:
        cursor.execute("""
            SELECT id, exam_submission_id, approved_by_teacher_id, approval_note, approved_at
            FROM certificate_approvals
            WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id))
        return cursor.fetchone()
    except sqlite3.OperationalError:
        return None


def get_certificate_approval_status(student_id: int, course_id: int) -> dict:
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT es.id, es.result, es.status, es.total_awarded, es.total_max, es.percentage
            FROM exam_submissions es
            JOIN exam_papers ep ON ep.id = es.paper_id
            WHERE ep.course_id = ? AND es.student_id = ? AND es.status = 'approved'
            ORDER BY es.id DESC LIMIT 1
        """, (course_id, student_id))
        exam = cursor.fetchone()
        approval = _certificate_approval_row(cursor, student_id, course_id)
        admin_approval = _admin_certificate_approval_row(
            cursor, student_id, course_id)
        effective = approval or admin_approval
        cursor.execute("SELECT certificate_code FROM certificates WHERE student_id = ? AND course_id = ?", (student_id, course_id))
        cert = cursor.fetchone()
        return {
            "has_approved_pass": bool(exam and exam[1] == "PASS"),
            "approved_exam_submission_id": exam[0] if exam else None,
            "exam_result": exam[1] if exam else None,
            "exam_total_awarded": exam[3] if exam else None,
            "exam_total_max": exam[4] if exam else None,
            "exam_percentage": exam[5] if exam else None,
            "certificate_approved": effective is not None,
            "certificate_approved_for_submission": int(effective[1]) if effective else None,
            "certificate_approval_note": effective[3] if effective else None,
            "certificate_approved_at": effective[4] if effective else None,
            "certificate_approved_by_teacher_id": approval[2] if approval else None,
            "certificate_approved_by_admin": admin_approval[2] if admin_approval else None,
            "certificate_code": cert[0] if cert else None,
        }
    finally:
        conn.close()


def approve_certificate_for_course(teacher_id: int, student_id: int, course_id: int, approval_note: str = "") -> dict:
    """Separate teacher certificate approval step; issues certificate only after approval."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("SELECT id, title, course_type, program_code FROM courses WHERE id = ? AND is_active = 1", (course_id,))
        course = cursor.fetchone()
        if not course:
            conn.rollback()
            raise PermissionError("The course does not exist.")
        _assert_teacher_can_manage_course(cursor, teacher_id, course[2], course_id)
        cursor.execute("SELECT name FROM students WHERE id = ?", (student_id,))
        student = cursor.fetchone()
        if not student:
            conn.rollback()
            raise PermissionError("The student does not exist.")
        cursor.execute("SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        teacher = cursor.fetchone()
        teacher_name = teacher[0] if teacher else ""

        cursor.execute("SELECT certificate_code FROM certificates WHERE student_id = ? AND course_id = ?", (student_id, course_id))
        existing_cert = cursor.fetchone()
        if existing_cert:
            conn.rollback()
            return {"already_issued": True, "certificate_code": existing_cert[0]}

        cursor.execute("""
            SELECT es.id, es.result
            FROM exam_submissions es
            JOIN exam_papers ep ON ep.id = es.paper_id
            WHERE ep.course_id = ? AND es.student_id = ? AND es.status = 'approved'
            ORDER BY es.id DESC LIMIT 1
        """, (course_id, student_id))
        exam = cursor.fetchone()
        if not exam or exam[1] != "PASS":
            conn.rollback()
            raise PermissionError("Certificate approval requires a teacher-approved PASS exam result.")

        note = str(approval_note or "").strip()
        try:
            cursor.execute("SELECT id, exam_submission_id FROM certificate_approvals WHERE student_id = ? AND course_id = ?", (student_id, course_id))
            approval = cursor.fetchone()
        except sqlite3.OperationalError:
            conn.rollback()
            raise PermissionError("Certificate approval is unavailable because the approval schema is missing. No certificate was issued.")

        if not approval:
            cursor.execute("""
                INSERT INTO certificate_approvals
                    (student_id, course_id, exam_submission_id, approved_by_teacher_id, approval_note)
                VALUES (?, ?, ?, ?, ?)
            """, (student_id, course_id, exam[0], teacher_id, note))
        elif int(approval[1]) != int(exam[0]):
            cursor.execute("""
                UPDATE certificate_approvals
                SET exam_submission_id = ?, approved_by_teacher_id = ?, approval_note = ?, approved_at = CURRENT_TIMESTAMP
                WHERE student_id = ? AND course_id = ?
            """, (exam[0], teacher_id, note, student_id, course_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    cert_code = issue_course_certificate(student_id, course_id)
    if not cert_code:
        raise PermissionError("Certificate was not issued. Ensure course completion and approved PASS exam requirements are met.")

    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        msg = f"Your certificate for {course[1]} was approved by your teacher and is ready to view/download. Certificate code: {cert_code}."
        if str(approval_note or "").strip():
            msg += f" Note: {str(approval_note).strip()[:300]}"
        _insert_notification(cursor, student_id, "certificate_approved", "Certificate approved", msg)
        _fanout_parent_notifications(
            cursor, student_id, "certificate_approved",
            f"{student[0]}'s certificate approved: {course[1]}",
            msg,
        )
        _insert_admin_notification(cursor, "certificate_approved", f"Certificate approved: {course[1]}",
            f"Teacher approved certificate for {student[0]} in {course[1]} ({cert_code}).",
            actor_type="teacher", actor_name=teacher_name, related_student_id=student_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    try:
        from utils.notification_dispatch import notify_parents_post_commit
        notify_parents_post_commit(
            student_id, "certificate_approved",
            f"{student[0]}'s certificate approved: {course[1]}", msg)
    except Exception:
        pass
    return {"already_issued": False, "certificate_code": cert_code, "approved_exam_submission_id": exam[0]}


def admin_certificate_approvals_available() -> bool:
    """Return True only when the admin_certificate_approvals migration exists."""
    conn = get_connection()
    try:
        return _table_exists(conn.cursor(), "admin_certificate_approvals")
    finally:
        conn.close()


def create_admin_certificate_approvals_schema() -> None:
    """Explicit additive migration for admin certificate approvals.

    Call only on a disposable database or after the live-database approval
    gate (database/migrations/20261226_admin_certificate_approvals.sql).
    This is deliberately separate from create_tables() so application
    startup never changes the live database schema.
    """
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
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
            )
        """)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _require_admin_certificate_approvals() -> None:
    if not admin_certificate_approvals_available():
        raise RuntimeError(
            "admin_certificate_approvals migration has not been applied. "
            "Run create_admin_certificate_approvals_schema() only after approval."
        )


def _admin_certificate_approval_row(cursor, student_id: int, course_id: int):
    try:
        return cursor.execute("""
            SELECT id, exam_submission_id, admin_email, approval_note, approved_at
            FROM admin_certificate_approvals
            WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id)).fetchone()
    except sqlite3.OperationalError:
        return None


def get_admin_certificate_approval_candidates(admin_session: dict) -> list[dict]:
    """Students with a teacher-approved PASS Final Exam result, an active
    course, and no issued certificate yet — eligible for admin certificate
    approval on Admin-managed courses."""
    _require_admin_session(admin_session)
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        rows = cursor.execute("""
            SELECT es.student_id, s.name, s.email, ep.course_id, c.title,
                   es.id, es.total_awarded, es.total_max, es.percentage,
                   es.approved_at
            FROM exam_submissions es
            JOIN exam_papers ep ON ep.id = es.paper_id
            JOIN courses c ON c.id = ep.course_id
                AND c.is_active = 1 AND c.teacher_id IS NULL
            JOIN students s ON s.id = es.student_id
            WHERE es.status = 'approved' AND es.result = 'PASS'
              AND NOT EXISTS (
                  SELECT 1 FROM certificates cert
                  WHERE cert.student_id = es.student_id
                    AND cert.course_id = ep.course_id
              )
            ORDER BY es.student_id, ep.course_id, es.id DESC
        """).fetchall()
        # keep only the latest approved PASS per student+course
        seen = set()
        out = []
        for r in rows:
            key = (r[0], r[3])
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "student_id": r[0], "student_name": r[1], "student_email": r[2],
                "course_id": r[3], "course_title": r[4],
                "exam_submission_id": r[5], "total_awarded": r[6],
                "total_max": r[7], "percentage": r[8],
                "exam_approved_at": r[9],
                "admin_approved": _admin_certificate_approval_row(
                    cursor, r[0], r[3]) is not None,
            })
        return out
    finally:
        conn.close()


def approve_certificate_as_admin(
    admin_session: dict, student_id: int, course_id: int,
    approval_note: str = "",
) -> dict:
    """Admin certificate approval for Admin-managed courses.

    Applies the SAME eligibility gates as the teacher workflow (active
    Admin-managed course, latest exam submission teacher-approved PASS,
    no existing certificate) but records the approver in
    admin_certificate_approvals with the admin's email — never a fake
    teacher id. Result approval and certificate approval remain separate
    stages. Courses with an assigned teacher must use the teacher
    workflow; admin approval is refused for them.
    """
    _require_admin_session(admin_session)
    _require_admin_certificate_approvals()
    admin_email = str(admin_session.get("email") or "admin").strip()
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, title FROM courses "
            "WHERE id = ? AND is_active = 1 AND teacher_id IS NULL",
            (course_id,))
        course = cursor.fetchone()
        if not course:
            conn.rollback()
            raise PermissionError(
                "Admin certificate approval requires an active "
                "Admin-managed course (no assigned teacher).")
        cursor.execute("SELECT name FROM students WHERE id = ?", (student_id,))
        student = cursor.fetchone()
        if not student:
            conn.rollback()
            raise PermissionError("The student does not exist.")

        cursor.execute(
            "SELECT certificate_code FROM certificates "
            "WHERE student_id = ? AND course_id = ?", (student_id, course_id))
        existing_cert = cursor.fetchone()
        if existing_cert:
            conn.rollback()
            return {"already_issued": True, "certificate_code": existing_cert[0]}

        cursor.execute("""
            SELECT es.id, es.result
            FROM exam_submissions es
            JOIN exam_papers ep ON ep.id = es.paper_id
            WHERE ep.course_id = ? AND es.student_id = ? AND es.status = 'approved'
            ORDER BY es.id DESC LIMIT 1
        """, (course_id, student_id))
        exam = cursor.fetchone()
        if not exam or exam[1] != "PASS":
            conn.rollback()
            raise PermissionError(
                "Certificate approval requires a teacher-approved PASS exam result.")

        note = str(approval_note or "").strip()
        approval = _admin_certificate_approval_row(cursor, student_id, course_id)
        if not approval:
            cursor.execute("""
                INSERT INTO admin_certificate_approvals
                    (student_id, course_id, exam_submission_id, admin_email, approval_note)
                VALUES (?, ?, ?, ?, ?)
            """, (student_id, course_id, exam[0], admin_email, note))
        elif int(approval[1]) != int(exam[0]):
            cursor.execute("""
                UPDATE admin_certificate_approvals
                SET exam_submission_id = ?, admin_email = ?, approval_note = ?,
                    approved_at = CURRENT_TIMESTAMP
                WHERE student_id = ? AND course_id = ?
            """, (exam[0], admin_email, note, student_id, course_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    cert_code = issue_course_certificate(student_id, course_id)
    if not cert_code:
        raise PermissionError(
            "Certificate was not issued. Ensure course completion and "
            "approved PASS exam requirements are met.")

    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        msg = (f"Your certificate for {course[1]} was approved by the "
               f"administrator and is ready to view/download. "
               f"Certificate code: {cert_code}.")
        if note:
            msg += f" Note: {note[:300]}"
        _insert_notification(cursor, student_id, "certificate_approved",
                             "Certificate approved", msg)
        _fanout_parent_notifications(
            cursor, student_id, "certificate_approved",
            f"{student[0]}'s certificate approved: {course[1]}", msg)
        _insert_admin_notification(
            cursor, "certificate_approved",
            f"Certificate approved (admin): {course[1]}",
            f"Admin {admin_email} approved certificate for {student[0]} "
            f"in {course[1]} ({cert_code}).",
            actor_type="admin", actor_name=admin_email,
            related_student_id=student_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    try:
        from utils.notification_dispatch import notify_parents_post_commit
        notify_parents_post_commit(
            student_id, "certificate_approved",
            f"{student[0]}'s certificate approved: {course[1]}", msg)
    except Exception:
        pass
    return {"already_issued": False, "certificate_code": cert_code,
            "approved_exam_submission_id": exam[0],
            "approved_by_admin": admin_email}


def _generate_certificate_code(course_slug: str) -> str:
    """Cryptographically random certificate code.

    Format stays ``LAI-2026-<COURSE_SLUG4>-<8 digits>`` for readability, but the
    suffix uses ``secrets.randbelow`` (CSPRNG) over 100,000,000 values instead of
    ``random.randint`` over 10,000 — ~10,000x larger per-course code space.
    """
    slug_code = (course_slug or "LEARN").replace("-", "")[:4].upper()
    return f"LAI-2026-{slug_code}-{secrets.randbelow(100_000_000):08d}"


def issue_course_certificate(student_id: int, course_id: int, grade_honors: str = "High Honors Distinction (100% Mastery)"):
    """Issue certificate only after completion + approved PASS + separate teacher certificate approval."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()

        cursor.execute("SELECT certificate_code FROM certificates WHERE student_id = ? AND course_id = ?", (student_id, course_id))
        existing = cursor.fetchone()
        if existing:
            conn.rollback()
            return existing[0]

        cursor.execute("""
            SELECT slug, title, completion_pct_required, quiz_pass_pct_required, course_type, modules_json
            FROM courses WHERE id = ?
        """, (course_id,))
        course = cursor.fetchone()
        if not course:
            raise ValueError("The course does not exist.")
        cursor.execute("""
            SELECT progress_pct, completed_modules FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id))
        enrollment = cursor.fetchone()
        if not enrollment:
            conn.rollback()
            return None
        _topic_details = _course_topic_completion_details(
            cursor, student_id, course_id)
        if _topic_details["total_topics"] > 0:
            # Topic-driven courses (academic/skill): every active topic must
            # be mastered — mirrors get_course_completion_status eligibility.
            if not _topic_details["all_topics_passed"]:
                conn.rollback()
                return None
        else:
            if (enrollment[0] or 0) < course[2]:
                conn.rollback()
                return None

        if course[3]:
            cursor.execute("""
                SELECT q.id
                FROM topic_quizzes q
                JOIN course_topics topic ON topic.id = q.topic_id AND topic.is_active = 1
                JOIN course_chapters chapter ON chapter.id = topic.chapter_id
                WHERE chapter.course_id = ? AND chapter.is_active = 1 AND q.is_active = 1
            """, (course_id,))
            quiz_ids = [row[0] for row in cursor.fetchall()]
            if not quiz_ids:
                conn.rollback()
                return None
            for quiz_id in quiz_ids:
                cursor.execute("""
                    SELECT percentage FROM topic_quiz_attempts
                    WHERE quiz_id = ? AND student_id = ?
                    ORDER BY id DESC LIMIT 1
                """, (quiz_id, student_id))
                attempt = cursor.fetchone()
                if not attempt or attempt[0] < course[3]:
                    conn.rollback()
                    return None

        cursor.execute("SELECT id FROM exam_papers WHERE course_id = ? AND status = 'published' ORDER BY id DESC LIMIT 1", (course_id,))
        exam_paper = cursor.fetchone()
        if not exam_paper:
            conn.rollback()
            return None
        cursor.execute("""
            SELECT id, result FROM exam_submissions
            WHERE paper_id = ? AND student_id = ? AND status = 'approved'
            ORDER BY id DESC LIMIT 1
        """, (exam_paper[0], student_id))
        exam_result = cursor.fetchone()
        if not exam_result or exam_result[1] != "PASS":
            conn.rollback()
            return None

        approval = _certificate_approval_row(cursor, student_id, course_id)
        admin_approval = _admin_certificate_approval_row(
            cursor, student_id, course_id)
        approval_submission = (
            approval[1] if approval
            else admin_approval[1] if admin_approval else None)
        if approval_submission is None or int(approval_submission) != int(exam_result[0]):
            conn.rollback()
            return None

        slug_code = course[0]
        # CSPRNG code with collision retry: never reuse another certificate's code.
        cert_code = None
        for _ in range(10):
            candidate = _generate_certificate_code(slug_code)
            taken = cursor.execute(
                "SELECT 1 FROM certificates WHERE certificate_code = ?",
                (candidate,)).fetchone()
            if not taken:
                cert_code = candidate
                break
        if cert_code is None:
            conn.rollback()
            return None
        raw_sig = f"LearnAI:{student_id}:{course_id}:{cert_code}:Verified"
        verification_hash = hashlib.sha256(raw_sig.encode()).hexdigest()[:16].upper()
        issue_date = datetime.now().date().isoformat()

        cursor.execute("""
            INSERT OR IGNORE INTO certificates (
                student_id, course_id, certificate_code, issue_date,
                grade_honors, verification_hash
            ) VALUES (?, ?, ?, ?, ?, ?)
        """, (student_id, course_id, cert_code, issue_date, grade_honors, verification_hash))
        if cursor.rowcount != 1:
            cursor.execute("SELECT certificate_code FROM certificates WHERE student_id = ? AND course_id = ?", (student_id, course_id))
            existing = cursor.fetchone()
            conn.rollback()
            return existing[0] if existing else None
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    try:
        # Certificate approved is the canonical parent-email milestone;
        # issue dispatch keeps in-app/audit records without duplicate email.
        dispatch_student_learning_event(
            student_id, "certificate_issued",
            f"Certificate issued: {course[1]}",
            f"Certificate {cert_code} for {course[1]} ({grade_honors}).",
            send_email=False)
    except Exception:
        pass

    award_student_badge(student_id, f"cert_{course_id}", f"{course[1]} Graduate", "🎓", f"Successfully completed all modules of {course[1]}")
    add_student_xp(student_id, 150)
    return cert_code


def get_student_certificates(student_id: int):
    """Retrieves all verified certificates earned by a student."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT cert.id, cert.certificate_code, cert.issue_date, cert.grade_honors,
               cert.verification_hash, c.id, c.title, c.category, c.level, c.duration, c.icon,
               s.name, s.email,
               (SELECT es.total_awarded FROM exam_submissions es
                JOIN exam_papers ep ON ep.id = es.paper_id
                WHERE ep.course_id = c.id AND es.student_id = cert.student_id
                  AND es.status = 'approved'
                ORDER BY es.id DESC LIMIT 1),
               (SELECT es.total_max FROM exam_submissions es
                JOIN exam_papers ep ON ep.id = es.paper_id
                WHERE ep.course_id = c.id AND es.student_id = cert.student_id
                  AND es.status = 'approved'
                ORDER BY es.id DESC LIMIT 1),
               (SELECT es.percentage FROM exam_submissions es
                JOIN exam_papers ep ON ep.id = es.paper_id
                WHERE ep.course_id = c.id AND es.student_id = cert.student_id
                  AND es.status = 'approved'
                ORDER BY es.id DESC LIMIT 1),
               (SELECT es.result FROM exam_submissions es
                JOIN exam_papers ep ON ep.id = es.paper_id
                WHERE ep.course_id = c.id AND es.student_id = cert.student_id
                  AND es.status = 'approved'
                ORDER BY es.id DESC LIMIT 1),
               (SELECT es.approved_at FROM exam_submissions es
                JOIN exam_papers ep ON ep.id = es.paper_id
                WHERE ep.course_id = c.id AND es.student_id = cert.student_id
                  AND es.status = 'approved'
                ORDER BY es.id DESC LIMIT 1)
        FROM certificates cert
        JOIN courses c ON cert.course_id = c.id
        JOIN students s ON cert.student_id = s.id
        WHERE cert.student_id = ?
        ORDER BY cert.id DESC
    """, (student_id,))
    rows = cursor.fetchall()
    conn.close()

    certs = []
    for r in rows:
        certs.append({
            "id": r[0],
            "certificate_code": r[1],
            "issue_date": r[2],
            "grade_honors": r[3],
            "verification_hash": r[4],
            "course_id": r[5],
            "course_title": r[6],
            "category": r[7],
            "level": r[8],
            "duration": r[9],
            "icon": r[10],
            "student_name": r[11],
            "student_email": r[12],
            "exam_total_awarded": r[13],
            "exam_total_max": r[14],
            "exam_percentage": r[15],
            "exam_result": r[16],
            "exam_approved_at": r[17],
        })
    return certs


# -------------------------------------------------------------
# CERTIFICATE VERIFICATION RATE LIMITING
# -------------------------------------------------------------
# Persistent, database-backed throttle for the public certificate
# verification endpoint. Limits FAILED lookups per client key per hour.
#
# LIMITATION (documented, not hidden): the client key is derived from the
# X-Forwarded-For header when available, else "anonymous". Streamlit Cloud
# does not expose a trustworthy per-user identity, so a determined attacker
# can rotate IPs/sessions to bypass this control. This is defense-in-depth
# against casual code enumeration — the real protection is the
# cryptographically random certificate codes themselves.
_CERT_VERIFY_WINDOW_SECONDS = 3600
_CERT_VERIFY_MAX_FAILURES = 10
_CERT_VERIFY_PRUNE_SECONDS = 24 * 3600


def _ensure_cert_verify_attempts_table(conn) -> None:
    """Lazily create the throttle table on either backend.

    Uses only portable column types so the same DDL works on SQLite and
    PostgreSQL (the PG schema file is not required to contain this table).
    Skips the CREATE when the table already exists so read-only
    maintenance mode does not trip the write guard on every verify.
    """
    if _table_exists(conn.cursor(), "cert_verify_attempts"):
        return
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cert_verify_attempts (
            client_key TEXT NOT NULL,
            attempted_code TEXT NOT NULL,
            success INTEGER NOT NULL DEFAULT 0,
            attempted_at TEXT NOT NULL
        )
    """)


def cert_verify_throttled(client_key: str) -> bool:
    """True when client_key has too many failed verifications in the window."""
    conn = get_connection()
    try:
        _ensure_cert_verify_attempts_table(conn)
        cutoff = (datetime.now(timezone.utc)
                  - timedelta(seconds=_CERT_VERIFY_WINDOW_SECONDS)).isoformat()
        row = conn.execute("""
            SELECT COUNT(*) FROM cert_verify_attempts
            WHERE client_key = ? AND success = 0 AND attempted_at >= ?
        """, (str(client_key), cutoff)).fetchone()
        return bool(row and row[0] >= _CERT_VERIFY_MAX_FAILURES)
    finally:
        conn.close()


def record_cert_verify_attempt(client_key: str, code: str, success: bool) -> None:
    """Log one verification attempt; opportunistically prune old rows."""
    conn = get_connection()
    try:
        _ensure_cert_verify_attempts_table(conn)
        conn.execute("""
            INSERT INTO cert_verify_attempts
                (client_key, attempted_code, success, attempted_at)
            VALUES (?, ?, ?, ?)
        """, (str(client_key), str(code)[:64], 1 if success else 0,
              datetime.now(timezone.utc).isoformat()))
        prune_cutoff = (datetime.now(timezone.utc)
                        - timedelta(seconds=_CERT_VERIFY_PRUNE_SECONDS)).isoformat()
        conn.execute(
            "DELETE FROM cert_verify_attempts WHERE attempted_at < ?",
            (prune_cutoff,))
        conn.commit()
    except Exception:
        conn.rollback()
    finally:
        conn.close()


def get_certificate_by_code(cert_code: str):
    """Verifies a certificate code across the platform."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT cert.certificate_code, cert.issue_date, cert.grade_honors,
               c.title, c.level,
               s.name
        FROM certificates cert
        JOIN courses c ON cert.course_id = c.id
        JOIN students s ON cert.student_id = s.id
        WHERE cert.certificate_code = ?
    """, (cert_code.strip().upper(),))
    r = cursor.fetchone()
    conn.close()
    if not r:
        return None
    return {
        "certificate_code": r[0],
        "issue_date": r[1],
        "grade_honors": r[2],
        "course_title": r[3],
        "level": r[4],
        "student_name": r[5],
    }

# -------------------------------------------------------------
# AI QUESTION PAPERS (teacher-authored, draft -> approved)
# -------------------------------------------------------------

def _assert_paper_teacher(cursor, teacher_id: int, paper_id: int):
    cursor.execute("""
        SELECT p.course_id, c.course_type, c.program_code
        FROM question_papers p
        JOIN courses c ON c.id = p.course_id
        WHERE p.id = ?
    """, (paper_id,))
    row = cursor.fetchone()
    if not row:
        raise PermissionError("The question paper does not exist.")
    _assert_teacher_can_manage_course(cursor, teacher_id, row[2], row[0])
    return row


def _validate_paper_questions(questions):
    if not isinstance(questions, list) or not questions:
        raise ValueError("At least one question is required.")
    clean = []
    for q in questions:
        if not isinstance(q, dict):
            raise ValueError("Each question must be an object.")
        qtype = q.get("qtype")
        if qtype not in ("mcq", "short", "long"):
            raise ValueError("Question type must be mcq, short or long.")
        prompt = str(q.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("Every question needs a prompt.")
        marks = q.get("marks", 1)
        if not isinstance(marks, int) or marks <= 0:
            raise ValueError("Marks must be a positive whole number.")
        options = q.get("options")
        options_json = None
        answer_key = q.get("answer_key")
        if qtype == "mcq":
            if not isinstance(options, list) or len(options) < 2:
                raise ValueError("MCQ questions need at least two options.")
            options_json = json.dumps([str(o) for o in options])
            if answer_key is None or str(answer_key).strip() == "":
                raise ValueError("MCQ questions need an answer key.")
        clean.append({
            "qtype": qtype,
            "prompt": prompt,
            "options_json": options_json,
            "answer_key": None if answer_key is None else str(answer_key).strip(),
            "model_answer": (
                None if q.get("model_answer") is None
                else str(q.get("model_answer")).strip()
            ),
            "marks": marks,
        })
    return clean


def create_question_paper(teacher_id: int, course_id: int, topic_label: str,
                          difficulty: str, questions: list):
    """Create a draft question paper. Teacher approval required before students see it."""
    create_tables()
    if difficulty not in ("Easy", "Medium", "Hard", "Mixed"):
        raise ValueError("Difficulty must be Easy, Medium, Hard or Mixed.")
    topic_label = str(topic_label or "").strip()
    if not topic_label:
        raise ValueError("A topic label is required.")
    clean = _validate_paper_questions(questions)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_can_manage_course(cursor, teacher_id, None, course_id)
        cursor.execute("""
            INSERT INTO question_papers
                (teacher_id, course_id, topic_label, difficulty, total_marks, status)
            VALUES (?, ?, ?, ?, ?, 'draft')
        """, (teacher_id, course_id, topic_label, difficulty,
              sum(q["marks"] for q in clean)))
        paper_id = cursor.lastrowid
        for pos, q in enumerate(clean):
            cursor.execute("""
                INSERT INTO paper_questions
                    (paper_id, qtype, prompt, options_json, answer_key,
                     model_answer, marks, position)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (paper_id, q["qtype"], q["prompt"], q["options_json"],
                  q["answer_key"], q["model_answer"], q["marks"], pos))
        conn.commit()
        return paper_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_question_papers(teacher_id: int):
    """List papers created by this teacher with question counts."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT p.id, p.course_id, c.title, p.topic_label, p.difficulty,
               p.total_marks, p.status, p.created_at, p.updated_at,
               COUNT(q.id)
        FROM question_papers p
        JOIN courses c ON c.id = p.course_id
        LEFT JOIN paper_questions q ON q.paper_id = p.id
        WHERE p.teacher_id = ?
        GROUP BY p.id, c.id
        ORDER BY p.id DESC
    """, (teacher_id,))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "course_id": r[1], "course_title": r[2],
        "topic_label": r[3], "difficulty": r[4], "total_marks": r[5],
        "status": r[6], "created_at": r[7], "updated_at": r[8],
        "question_count": r[9],
    } for r in rows]


def _paper_questions_rows(cursor, paper_id):
    cursor.execute("""
        SELECT id, qtype, prompt, options_json, answer_key, model_answer,
               marks, position
        FROM paper_questions WHERE paper_id = ? ORDER BY position, id
    """, (paper_id,))
    return [{
        "id": r[0], "qtype": r[1], "prompt": r[2],
        "options": json.loads(r[3]) if r[3] else None,
        "answer_key": r[4], "model_answer": r[5],
        "marks": r[6], "position": r[7],
    } for r in cursor.fetchall()]


def get_paper_questions(paper_id: int, teacher_id: int):
    """Fetch questions for a paper the teacher is authorized to manage."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _assert_paper_teacher(cursor, teacher_id, paper_id)
        return _paper_questions_rows(cursor, paper_id)
    finally:
        conn.close()


def update_paper_question(question_id: int, teacher_id: int, **fields):
    """Edit one question's content. Only the owning teacher may edit."""
    allowed = {"prompt", "options", "answer_key", "model_answer", "marks", "qtype"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return False
    if "qtype" in updates and updates["qtype"] not in ("mcq", "short", "long"):
        raise ValueError("Question type must be mcq, short or long.")
    if "marks" in updates and (not isinstance(updates["marks"], int) or updates["marks"] <= 0):
        raise ValueError("Marks must be a positive whole number.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id FROM paper_questions q
            JOIN question_papers p ON p.id = q.paper_id
            WHERE q.id = ?
        """, (question_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The question does not exist.")
        _assert_paper_teacher(cursor, teacher_id, row[0])
        sets, params = [], []
        if "prompt" in updates:
            sets.append("prompt = ?")
            params.append(str(updates["prompt"]).strip())
        if "options" in updates:
            sets.append("options_json = ?")
            params.append(json.dumps([str(o) for o in updates["options"]]))
        if "answer_key" in updates:
            sets.append("answer_key = ?")
            params.append(str(updates["answer_key"]).strip())
        if "model_answer" in updates:
            sets.append("model_answer = ?")
            params.append(str(updates["model_answer"]).strip())
        if "marks" in updates:
            sets.append("marks = ?")
            params.append(updates["marks"])
        if "qtype" in updates:
            sets.append("qtype = ?")
            params.append(updates["qtype"])
        params.append(question_id)
        cursor.execute(
            f"UPDATE paper_questions SET {', '.join(sets)} WHERE id = ?", params
        )
        cursor.execute("""
            UPDATE question_papers SET total_marks = (
                SELECT COALESCE(SUM(marks), 0) FROM paper_questions WHERE paper_id = ?
            ), updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (row[0], row[0]))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_paper_question(question_id: int, teacher_id: int):
    """Remove one question from a paper (own papers only)."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id FROM paper_questions q
            JOIN question_papers p ON p.id = q.paper_id
            WHERE q.id = ?
        """, (question_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The question does not exist.")
        _assert_paper_teacher(cursor, teacher_id, row[0])
        cursor.execute("DELETE FROM paper_questions WHERE id = ?", (question_id,))
        cursor.execute("""
            UPDATE question_papers SET total_marks = (
                SELECT COALESCE(SUM(marks), 0) FROM paper_questions WHERE paper_id = ?
            ), updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (row[0], row[0]))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def add_paper_question(paper_id: int, teacher_id: int, question: dict):
    """Append a manually authored question to an existing paper."""
    clean = _validate_paper_questions([question])[0]
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_paper_teacher(cursor, teacher_id, paper_id)
        cursor.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM paper_questions WHERE paper_id = ?",
            (paper_id,),
        )
        pos = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO paper_questions
                (paper_id, qtype, prompt, options_json, answer_key,
                 model_answer, marks, position)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (paper_id, clean["qtype"], clean["prompt"], clean["options_json"],
              clean["answer_key"], clean["model_answer"], clean["marks"], pos))
        cursor.execute("""
            UPDATE question_papers SET total_marks = (
                SELECT COALESCE(SUM(marks), 0) FROM paper_questions WHERE paper_id = ?
            ), updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (paper_id, paper_id))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_paper_status(paper_id: int, teacher_id: int, status: str):
    """Approve or revert a paper to draft. Only draft/approved states exist."""
    if status not in ("draft", "approved"):
        raise ValueError("Status must be draft or approved.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_paper_teacher(cursor, teacher_id, paper_id)
        cursor.execute("""
            UPDATE question_papers
            SET status = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (status, paper_id))
        if status == "approved":
            cursor.execute("""
                SELECT p.course_id, p.topic_label, p.total_marks, c.title
                FROM question_papers p JOIN courses c ON c.id = p.course_id
                WHERE p.id = ?
            """, (paper_id,))
            paper = cursor.fetchone()
            if paper:
                enrolled = [
                    int(r[0]) for r in cursor.execute(
                        "SELECT student_id FROM enrollments WHERE course_id = ?",
                        (paper[0],),
                    ).fetchall()
                ]
                notif_title = f"New Practice Paper: {paper[1]}"
                notif_message = (
                    f"A new {paper[3]} practice paper \"{paper[1]}\" "
                    f"({paper[2]} marks) is now available."
                )
                for sid in enrolled:
                    _insert_notification(
                        cursor, sid, "paper_published", notif_title,
                        notif_message, related_question_paper_id=paper_id)
                    _fanout_parent_notifications(
                        cursor, sid, "paper_published", notif_title,
                        notif_message, related_question_paper_id=paper_id)
                cursor.execute(
                    "SELECT name FROM teachers WHERE id = ?", (teacher_id,))
                _tn = cursor.fetchone()
                _insert_admin_notification(
                    cursor, "paper_published",
                    f"Question paper published: {paper[1]}",
                    f"{(_tn[0] if _tn else 'A teacher')} published "
                    f"\"{paper[1]}\" ({paper[2]} marks) for {paper[3]} "
                    f"to {len(enrolled)} student(s).",
                    actor_type="teacher",
                    actor_name=_tn[0] if _tn else "",
                    related_question_paper_id=paper_id)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Final Examination — papers, eligibility (F1). Separate subsystem: no link to
# practice papers, topic quizzes, remedial retests or diagnostic quizzes.
# ---------------------------------------------------------------------------

EXAM_TOTAL_MARKS = 70
EXAM_QUESTION_COUNT = 35
EXAM_QUESTION_MARKS = 2
EXAM_LEGACY_PAPER_ID = 1
EXAM_LEGACY_COURSE_ID = 39193


def _is_final_exam_manager(teacher_id: int) -> bool:
    """True if teacher_id is configured as a temporary global Final Exam
    manager via LEARNAI_FINAL_EXAM_MANAGER_IDS (comma-separated IDs).
    Exam-scoped only — grants no course/assignment/student privileges."""
    raw = get_config_value("LEARNAI_FINAL_EXAM_MANAGER_IDS")
    return str(teacher_id) in {
        t.strip() for t in raw.split(",") if t.strip()}


def _assert_exam_teacher(cursor, teacher_id: int, paper_id: int):
    cursor.execute("""
        SELECT p.course_id, c.course_type, c.program_code
        FROM exam_papers p
        JOIN courses c ON c.id = p.course_id
        WHERE p.id = ?
    """, (paper_id,))
    row = cursor.fetchone()
    if not row:
        raise PermissionError("The exam paper does not exist.")
    if _is_final_exam_manager(teacher_id):
        return row
    _assert_teacher_can_manage_course(cursor, teacher_id, row[2], row[0])
    return row


def _validate_exam_questions(questions):
    """Strict validation for every newly created or edited Final Exam paper."""
    if not isinstance(questions, list):
        raise ValueError("Final exam questions must be a list.")
    if len(questions) != EXAM_QUESTION_COUNT:
        raise ValueError(
            f"Final exam papers must contain exactly {EXAM_QUESTION_COUNT} questions.")
    clean = []
    for q in questions:
        if not isinstance(q, dict):
            raise ValueError("Each question must be an object.")
        qtype = q.get("qtype")
        if qtype != "mcq":
            raise ValueError(
                "Final exam papers must contain only MCQ questions; "
                "short, long and descriptive questions are not allowed.")
        prompt = str(q.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("Every question needs a prompt.")
        marks = q.get("marks")
        if isinstance(marks, bool) or not isinstance(marks, int) or marks != EXAM_QUESTION_MARKS:
            raise ValueError(
                f"Every Final exam MCQ must have exactly {EXAM_QUESTION_MARKS} marks.")
        options = q.get("options")
        if not isinstance(options, list) or len(options) != 4:
            raise ValueError("Every MCQ must have exactly four options: A, B, C, D.")
        clean_options = []
        for option in options:
            if not isinstance(option, str) or not option.strip():
                raise ValueError("Every MCQ option must be a non-empty string.")
            clean_options.append(option.strip())
        normalized = {o.lower() for o in clean_options}
        if len(normalized) != len(clean_options):
            raise ValueError(
                "Every MCQ must have four unique options; duplicate options are not allowed.")
        answer_key = q.get("answer_key")
        if not isinstance(answer_key, str) or not re.fullmatch(
                r"[A-D]", answer_key.strip().upper()):
            raise ValueError(
                "Every MCQ must have exactly one correct answer: A, B, C, or D.")
        clean.append({
            "qtype": qtype,
            "prompt": prompt,
            "options_json": json.dumps(clean_options),
            "answer_key": answer_key.strip().upper(),
            "model_answer": None,
            "marking_guide": (
                str(q["marking_guide"]).strip() if q.get("marking_guide") else None),
            "marks": EXAM_QUESTION_MARKS,
            "chapter_id": q.get("chapter_id"),
            "topic_id": q.get("topic_id"),
        })
    return clean


def _is_legacy_exam_paper(cursor, paper_id: int) -> bool:
    """Paper #1 is the only grandfathered mixed-format Final Exam."""
    cursor.execute(
        "SELECT id, course_id FROM exam_papers WHERE id = ?", (paper_id,))
    row = cursor.fetchone()
    return bool(row and row[0] == EXAM_LEGACY_PAPER_ID
                and row[1] == EXAM_LEGACY_COURSE_ID)


def _validate_exam_paper_rows(cursor, paper_id: int):
    """Validate all database rows for a new paper, with Paper #1 legacy exception."""
    if _is_legacy_exam_paper(cursor, paper_id):
        return
    rows = _exam_questions_rows(cursor, paper_id)
    _validate_exam_questions(rows)
    if sum(int(q["marks"]) for q in rows) != EXAM_TOTAL_MARKS:
        raise ValueError(
            f"Final exam papers must total exactly {EXAM_TOTAL_MARKS} marks.")


def validate_final_exam_paper(questions):
    """Public strict validator for callers and tests."""
    clean = _validate_exam_questions(questions)
    if sum(q["marks"] for q in clean) != EXAM_TOTAL_MARKS:
        raise ValueError(
            f"Final exam papers must total exactly {EXAM_TOTAL_MARKS} marks.")
    return clean


def _exam_questions_total(cursor, paper_id: int) -> int:
    cursor.execute(
        "SELECT COALESCE(SUM(marks), 0) FROM exam_questions WHERE paper_id = ?",
        (paper_id,))
    return int(cursor.fetchone()[0])


def _refresh_exam_paper_marks(cursor, paper_id: int):
    cursor.execute("""
        UPDATE exam_papers
        SET total_marks = (
                SELECT COALESCE(SUM(marks), 0) FROM exam_questions
                WHERE paper_id = ?
            ),
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (paper_id, paper_id))


def create_exam_paper_draft(teacher_id: int, course_id: int, title: str,
                            questions: list, generated_by: str = "manual"):
    """Create a draft Final Exam paper. Requires exactly 70 total marks."""
    create_tables()
    if generated_by not in ("manual", "gemini"):
        raise ValueError("generated_by must be 'manual' or 'gemini'.")
    title = str(title or "").strip()
    if not title:
        raise ValueError("An exam title is required.")
    clean = _validate_exam_questions(questions)
    if sum(q["marks"] for q in clean) != EXAM_TOTAL_MARKS:
        raise ValueError(
            f"Final exam papers must total exactly {EXAM_TOTAL_MARKS} marks.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if not _is_final_exam_manager(teacher_id):
            _assert_teacher_can_manage_course(cursor, teacher_id, None, course_id)
        cursor.execute("""
            INSERT INTO exam_papers
                (teacher_id, course_id, title, status, total_marks, generated_by)
            VALUES (?, ?, ?, 'draft', ?, ?)
        """, (teacher_id, course_id, title, EXAM_TOTAL_MARKS, generated_by))
        paper_id = cursor.lastrowid
        for pos, q in enumerate(clean):
            cursor.execute("""
                INSERT INTO exam_questions
                    (paper_id, chapter_id, topic_id, qtype, prompt,
                     options_json, answer_key, model_answer, marking_guide,
                     marks, position)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (paper_id, q["chapter_id"], q["topic_id"], q["qtype"],
                  q["prompt"], q["options_json"], q["answer_key"],
                  q["model_answer"], q["marking_guide"], q["marks"], pos))
        conn.commit()
        return paper_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_exam_papers_for_teacher(teacher_id: int):
    """List Final Exam papers visible to this teacher: own papers, papers
    for permission-granted courses, or all papers for a configured global
    Final Exam manager. Question counts included."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    if _is_final_exam_manager(teacher_id):
        cursor.execute("""
            SELECT p.id, p.course_id, c.title, p.title, p.status, p.total_marks,
                   p.generated_by, p.created_at, p.updated_at,
                   COUNT(q.id)
            FROM exam_papers p
            JOIN courses c ON c.id = p.course_id
            LEFT JOIN exam_questions q ON q.paper_id = p.id
            GROUP BY p.id, c.id
            ORDER BY p.id DESC
        """)
    else:
        cursor.execute("""
            SELECT p.id, p.course_id, c.title, p.title, p.status, p.total_marks,
                   p.generated_by, p.created_at, p.updated_at,
                   COUNT(q.id)
            FROM exam_papers p
            JOIN courses c ON c.id = p.course_id
            LEFT JOIN exam_questions q ON q.paper_id = p.id
            WHERE p.teacher_id = ?
               OR EXISTS (
                   SELECT 1 FROM teacher_course_permissions permission
                   WHERE permission.teacher_id = ?
                     AND permission.course_id = p.course_id
               )
            GROUP BY p.id, c.id
            ORDER BY p.id DESC
        """, (teacher_id, teacher_id))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "course_id": r[1], "course_title": r[2], "title": r[3],
        "status": r[4], "total_marks": r[5], "generated_by": r[6],
        "created_at": r[7], "updated_at": r[8], "question_count": r[9],
    } for r in rows]


def _exam_questions_rows(cursor, paper_id):
    cursor.execute("""
        SELECT id, chapter_id, topic_id, qtype, prompt, options_json,
               answer_key, model_answer, marking_guide, marks, position
        FROM exam_questions WHERE paper_id = ? ORDER BY position, id
    """, (paper_id,))
    return [{
        "id": r[0], "chapter_id": r[1], "topic_id": r[2], "qtype": r[3],
        "prompt": r[4],
        "options": json.loads(r[5]) if r[5] else None,
        "answer_key": r[6], "model_answer": r[7], "marking_guide": r[8],
        "marks": r[9], "position": r[10],
    } for r in cursor.fetchall()]


def get_exam_questions(paper_id: int, teacher_id: int):
    """Fetch questions incl. answer keys — teacher authorization required."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _assert_exam_teacher(cursor, teacher_id, paper_id)
        return _exam_questions_rows(cursor, paper_id)
    finally:
        conn.close()


def update_exam_question(question_id: int, teacher_id: int, **fields):
    """Edit one exam question. Only the managing teacher may edit."""
    allowed = {"prompt", "options", "answer_key", "model_answer",
               "marking_guide", "marks", "qtype", "chapter_id", "topic_id"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return False
    if "qtype" in updates and updates["qtype"] != "mcq":
        raise ValueError("Final exam questions must remain MCQ; qtype cannot be changed.")
    if "marks" in updates and (
            not isinstance(updates["marks"], int) or updates["marks"] <= 0):
        raise ValueError("Marks must be a positive whole number.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id FROM exam_questions q
            JOIN exam_papers p ON p.id = q.paper_id
            WHERE q.id = ?
        """, (question_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The question does not exist.")
        _assert_exam_teacher(cursor, teacher_id, row[0])
        sets, params = [], []
        if "prompt" in updates:
            sets.append("prompt = ?")
            params.append(str(updates["prompt"]).strip())
        if "options" in updates:
            sets.append("options_json = ?")
            params.append(json.dumps([str(o) for o in updates["options"]]))
        if "answer_key" in updates:
            sets.append("answer_key = ?")
            params.append(str(updates["answer_key"]).strip())
        if "model_answer" in updates:
            sets.append("model_answer = ?")
            params.append(str(updates["model_answer"]).strip())
        if "marking_guide" in updates:
            sets.append("marking_guide = ?")
            params.append(str(updates["marking_guide"]).strip())
        if "marks" in updates:
            sets.append("marks = ?")
            params.append(updates["marks"])
        if "qtype" in updates:
            sets.append("qtype = ?")
            params.append(updates["qtype"])
        if "chapter_id" in updates:
            sets.append("chapter_id = ?")
            params.append(updates["chapter_id"])
        if "topic_id" in updates:
            sets.append("topic_id = ?")
            params.append(updates["topic_id"])
        params.append(question_id)
        cursor.execute(
            f"UPDATE exam_questions SET {', '.join(sets)} WHERE id = ?", params)
        _refresh_exam_paper_marks(cursor, row[0])
        _validate_exam_paper_rows(cursor, row[0])
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_exam_question(question_id: int, teacher_id: int):
    """Remove one question from an exam paper (managing teacher only)."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id FROM exam_questions q
            JOIN exam_papers p ON p.id = q.paper_id
            WHERE q.id = ?
        """, (question_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The question does not exist.")
        _assert_exam_teacher(cursor, teacher_id, row[0])
        cursor.execute("DELETE FROM exam_questions WHERE id = ?", (question_id,))
        _refresh_exam_paper_marks(cursor, row[0])
        _validate_exam_paper_rows(cursor, row[0])
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def add_exam_question(paper_id: int, teacher_id: int, question: dict):
    """Append a manually authored question to an existing exam paper."""
    clean = dict(question)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_exam_teacher(cursor, teacher_id, paper_id)
        if not _is_legacy_exam_paper(cursor, paper_id):
            existing = _exam_questions_rows(cursor, paper_id)
            if len(existing) >= EXAM_QUESTION_COUNT:
                raise ValueError(
                    "A Final exam already has exactly 35 questions; "
                    "delete or edit a question instead of adding another.")
            candidate = existing + [clean]
            clean_rows = _validate_exam_questions(candidate)
            clean = clean_rows[-1]
            clean["options_json"] = clean["options_json"]
        else:
            clean = {
                "chapter_id": clean.get("chapter_id"),
                "topic_id": clean.get("topic_id"),
                "qtype": clean.get("qtype"),
                "prompt": str(clean.get("prompt") or "").strip(),
                "options_json": json.dumps(clean.get("options") or []),
                "answer_key": clean.get("answer_key"),
                "model_answer": clean.get("model_answer"),
                "marking_guide": clean.get("marking_guide"),
                "marks": clean.get("marks"),
            }
        cursor.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM exam_questions "
            "WHERE paper_id = ?", (paper_id,))
        pos = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO exam_questions
                (paper_id, chapter_id, topic_id, qtype, prompt, options_json,
                 answer_key, model_answer, marking_guide, marks, position)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (paper_id, clean["chapter_id"], clean["topic_id"], clean["qtype"],
              clean["prompt"], clean["options_json"], clean["answer_key"],
              clean["model_answer"], clean["marking_guide"], clean["marks"], pos))
        _refresh_exam_paper_marks(cursor, paper_id)
        _validate_exam_paper_rows(cursor, paper_id)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_exam_paper_status(paper_id: int, teacher_id: int, status: str):
    """Transition an exam paper. Publishing requires exactly 70 marks and at
    least one question and a paper currently in approved status; it retires
    any previously published paper for the same course so only one published
    Final Exam exists per course."""
    if status not in ("draft", "approved", "published", "retired"):
        raise ValueError("Status must be draft, approved, published or retired.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        paper = _assert_exam_teacher(cursor, teacher_id, paper_id)
        legacy_paper = _is_legacy_exam_paper(cursor, paper_id)
        if status in ("approved", "published") and not legacy_paper:
            _validate_exam_paper_rows(cursor, paper_id)
        if status == "published":
            cursor.execute(
                "SELECT status FROM exam_papers WHERE id = ?",
                (paper_id,),
            )
            current_status = cursor.fetchone()[0]
            if current_status != "approved":
                raise ValueError(
                    "An exam paper must be approved before it can be published.")
            total = _exam_questions_total(cursor, paper_id)
            cursor.execute(
                "SELECT COUNT(*) FROM exam_questions WHERE paper_id = ?",
                (paper_id,))
            if not legacy_paper and (
                    cursor.fetchone()[0] == 0 or total != EXAM_TOTAL_MARKS):
                raise ValueError(
                    f"An exam paper can only be published with exactly "
                    f"{EXAM_TOTAL_MARKS} marks and at least one question.")
            cursor.execute("""
                UPDATE exam_papers SET status = 'retired', updated_at = CURRENT_TIMESTAMP
                WHERE course_id = ? AND status = 'published' AND id != ?
            """, (paper[0], paper_id))
        cursor.execute("""
            UPDATE exam_papers
            SET status = ?,
                approved_at = CASE WHEN ? = 'approved' AND approved_at IS NULL
                                   THEN CURRENT_TIMESTAMP ELSE approved_at END,
                published_at = CASE WHEN ? = 'published' AND published_at IS NULL
                                    THEN CURRENT_TIMESTAMP ELSE published_at END,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (status, status, status, paper_id))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_published_exam_for_course(course_id: int):
    """The single published Final Exam paper for a course (internal use)."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, course_id, title, total_marks, published_at
            FROM exam_papers
            WHERE course_id = ? AND status = 'published'
            ORDER BY id DESC LIMIT 1
        """, (course_id,))
        row = cursor.fetchone()
        if not row:
            return None
        paper = {
            "id": row[0], "course_id": row[1], "title": row[2],
            "total_marks": row[3], "published_at": row[4],
            "questions": _exam_questions_rows(cursor, row[0]),
        }
        return paper
    finally:
        conn.close()


def get_published_exam_for_student(student_id: int, course_id: int):
    """Published exam for an enrolled student — answer keys and marking
    guides are stripped; students never receive them."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 1 FROM enrollments e
            JOIN courses c ON c.id = e.course_id
            WHERE e.student_id = ? AND e.course_id = ?
              AND c.is_active = 1 AND c.publication_status = 'published'
        """, (student_id, course_id))
        if not cursor.fetchone():
            raise PermissionError("This course is unavailable to the student.")
        # Server-side eligibility is enforced here too — an enrolled student
        # who has not completed every topic must not receive the paper.
        eligibility = _exam_eligibility_for_submission(
            cursor, student_id, course_id)
        if not eligibility.get("eligible"):
            return None
        paper = get_published_exam_for_course(course_id)
        if not paper:
            return None
        for q in paper["questions"]:
            q.pop("answer_key", None)
            q.pop("model_answer", None)
            q.pop("marking_guide", None)
        return paper
    finally:
        conn.close()


def _course_topic_completion_details(cursor, student_id: int, course_id: int) -> dict:
    """Server-side topic/resource/quiz completion details for Final Exam gating.

    A topic counts as passed only when topic_progress.completed is true. Topic
    completion is written only by the mastery path (quiz pass >= 80% / stricter
    teacher threshold), so this implies sequential unlock and quiz mastery.
    Resource completion is also reported explicitly because the workflow requires
    every required resource to be completed before the final exam opens.
    """
    cursor.execute("""
        SELECT t.id, t.title, ch.title, ch.position, t.position
        FROM course_topics t
        JOIN course_chapters ch ON ch.id = t.chapter_id
        WHERE ch.course_id = ? AND ch.is_active = 1 AND t.is_active = 1
        ORDER BY ch.position, ch.id, t.position, t.id
    """, (course_id,))
    topics = cursor.fetchall()
    total_topics = len(topics)
    if total_topics == 0:
        return {
            "total_topics": 0,
            "completed_topics": 0,
            "all_topics_passed": True,
            "remaining_topics": [],
            "remaining_count": 0,
        }

    cursor.execute("""
        SELECT id FROM enrollments
        WHERE student_id = ? AND course_id = ?
    """, (student_id, course_id))
    enrollment_row = cursor.fetchone()
    enrollment_id = enrollment_row[0] if enrollment_row else None

    # Batched lookups: one query per concern for ALL topics instead of
    # per-topic round-trips (critical on high-latency PostgreSQL poolers).
    topic_ids = [topic[0] for topic in topics]
    placeholders = ",".join("?" for _ in topic_ids)

    progress_rows = cursor.execute(f"""
        SELECT topic_id, completed FROM topic_progress
        WHERE student_id = ? AND topic_id IN ({placeholders})
    """, (student_id, *topic_ids)).fetchall()
    progress_by_topic = {row[0]: row[1] for row in progress_rows}

    resource_rows = None
    if enrollment_id:
        try:
            resource_rows = cursor.execute(f"""
                SELECT r.topic_id, r.category,
                       COUNT(r.id) AS total,
                       SUM(COALESCE(p.completed, 0)) AS completed
                FROM topic_resources r
                LEFT JOIN topic_resource_progress p
                  ON p.resource_id = r.id
                 AND p.student_id = ? AND p.enrollment_id = ?
                WHERE r.topic_id IN ({placeholders})
                GROUP BY r.topic_id, r.category
            """, (student_id, enrollment_id, *topic_ids)).fetchall()
        except sqlite3.OperationalError:
            # Legacy schemas may lack topic_resources.category and/or
            # topic_resource_progress. Fall back to best-effort counts.
            try:
                resource_rows = cursor.execute(f"""
                    SELECT r.topic_id, r.category, COUNT(r.id) AS total, 0 AS completed
                    FROM topic_resources r
                    WHERE r.topic_id IN ({placeholders})
                    GROUP BY r.topic_id, r.category
                """, topic_ids).fetchall()
            except sqlite3.OperationalError:
                resource_rows = cursor.execute(f"""
                    SELECT r.topic_id, NULL AS category, COUNT(r.id) AS total, 0 AS completed
                    FROM topic_resources r
                    WHERE r.topic_id IN ({placeholders})
                    GROUP BY r.topic_id
                """, topic_ids).fetchall()

    resources_by_topic: dict[int, dict] = {}
    if resource_rows is not None:
        for topic_id, category, total, completed in resource_rows:
            bucket = resources_by_topic.setdefault(topic_id, {})
            bucket[category] = {
                "resources": int(total or 0),
                "completed": int(completed or 0),
            }

    quiz_topic_ids = {
        row[0] for row in cursor.execute(f"""
            SELECT DISTINCT q.topic_id
            FROM topic_quizzes q
            WHERE q.topic_id IN ({placeholders}) AND q.is_active = 1
              AND EXISTS (SELECT 1 FROM topic_quiz_questions qq WHERE qq.quiz_id = q.id)
        """, topic_ids).fetchall()
    }

    required_categories = ["notes", "videos", "examples", "exercises"]
    remaining = []
    completed_topics = 0
    for topic_id, topic_title, chapter_title, _ch_pos, _t_pos in topics:
        topic_passed = bool(progress_by_topic.get(topic_id))

        if enrollment_id:
            categories = resources_by_topic.get(topic_id, {})
            missing_resources = [
                cat for cat in required_categories
                if cat not in categories or categories[cat]["resources"] == 0
            ]
            incomplete_resources = [
                cat for cat in required_categories
                if cat in categories
                and categories[cat]["completed"] != categories[cat]["resources"]
            ]
            resources_complete = not missing_resources and not incomplete_resources
        else:
            missing_resources = list(REQUIRED_RESOURCE_CATEGORIES)
            incomplete_resources = []
            resources_complete = False

        has_quiz = topic_id in quiz_topic_ids

        reasons = []
        if missing_resources:
            reasons.append(
                "missing required resources: " + ", ".join(missing_resources)
            )
        if incomplete_resources:
            reasons.append(
                "complete required resources: " + ", ".join(incomplete_resources)
            )
        if has_quiz and not topic_passed:
            reasons.append("pass topic quiz (minimum 8/10)")
        elif not has_quiz and not topic_passed:
            reasons.append("complete topic")

        # Final exam requires every topic passed/completed in sequence.
        # Quiz-gated topics can only be passed after required resources are complete.
        # Manual-completion topics (no active quiz) may have no configured resources.
        if topic_passed:
            completed_topics += 1
            continue

        remaining.append({
            "topic_id": topic_id,
            "topic_title": topic_title,
            "chapter_title": chapter_title,
            "topic_passed": topic_passed,
            "has_quiz": has_quiz,
            "resources_complete": resources_complete,
            "missing_resource_categories": missing_resources,
            "incomplete_resource_categories": incomplete_resources,
            "reason": "; ".join(reasons) if reasons else "topic not completed",
        })

    return {
        "total_topics": total_topics,
        "completed_topics": completed_topics,
        "all_topics_passed": completed_topics == total_topics and not remaining,
        "remaining_topics": remaining,
        "remaining_count": len(remaining),
    }


def get_course_completion_status(student_id: int, course_id: int, cursor=None) -> dict:
    """Server-side course-completion/final-exam gate status for one student+course.

    Includes exact remaining topics/resources and the published exam mapping for
    the requested course only. No UI/session state is trusted.
    """
    own_connection = cursor is None
    conn = get_connection() if own_connection else None
    try:
        if own_connection:
            cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.title, c.course_type, c.completion_pct_required,
                   c.is_active, c.publication_status, e.progress_pct
            FROM courses c
            JOIN enrollments e ON e.course_id = c.id AND e.student_id = ?
            WHERE c.id = ?
        """, (student_id, course_id))
        row = cursor.fetchone()
        if not row:
            return {
                "eligible": False,
                "reason": "not_enrolled",
                "total_topics": 0,
                "completed_topics": 0,
                "remaining_topics": [],
                "remaining_count": 0,
                "all_topics_passed": False,
                "exam_paper": None,
                "course": None,
            }
        course = {
            "id": row[0], "title": row[1], "course_type": row[2],
            "completion_pct_required": row[3], "is_active": row[4],
            "publication_status": row[5], "progress_pct": row[6],
        }

        cursor.execute("""
            SELECT id, title, status, total_marks, duration_minutes
            FROM exam_papers
            WHERE course_id = ? AND status = 'published'
            ORDER BY id DESC LIMIT 1
        """, (course_id,))
        paper_row = cursor.fetchone()
        exam_paper = None
        if paper_row:
            exam_paper = {
                "id": paper_row[0],
                "title": paper_row[1],
                "status": paper_row[2],
                "total_marks": paper_row[3],
                "duration_minutes": paper_row[4],
                "course_id": course_id,
            }

        if not course["is_active"] or course["publication_status"] != "published":
            return {
                "eligible": False,
                "reason": "course_unavailable",
                "course": course,
                "total_topics": 0,
                "completed_topics": 0,
                "remaining_topics": [],
                "remaining_count": 0,
                "all_topics_passed": False,
                "exam_paper": exam_paper,
            }

        details = _course_topic_completion_details(cursor, student_id, course_id)
        total_topics = details["total_topics"]
        completed_topics = details["completed_topics"]
        remaining_topics = details["remaining_topics"]

        if total_topics > 0:
            eligible = details["all_topics_passed"]
            reason = "" if eligible else "topics_incomplete"
            result = {
                "eligible": eligible,
                "reason": reason,
                "course": course,
                "total_topics": total_topics,
                "completed_topics": completed_topics,
                "remaining_topics": remaining_topics,
                "remaining_count": details["remaining_count"],
                "all_topics_passed": details["all_topics_passed"],
                "exam_paper": exam_paper,
            }
            return result

        eligible = (course["progress_pct"] or 0) >= course["completion_pct_required"]
        return {
            "eligible": eligible,
            "reason": "" if eligible else "course_incomplete",
            "course": course,
            "total_topics": 0,
            "completed_topics": 0,
            "remaining_topics": [],
            "remaining_count": 0,
            "all_topics_passed": eligible,
            "progress_pct": course["progress_pct"],
            "completion_pct_required": course["completion_pct_required"],
            "exam_paper": exam_paper,
        }
    finally:
        if own_connection:
            conn.close()


def exam_course_eligible(student_id: int, course_id: int, cursor=None):
    """Server-side Final Exam eligibility for a student+course.

    Topic-based courses (academic/skill with active course_topics): every
    active topic must be completed in topic_progress.
    Legacy/module courses (no active topics): enrollment progress must meet
    the course's completion_pct_required â€” same rule certificates use.
    Returns a dict; never raises for ineligibility (only for bad identities).
    """
    status = get_course_completion_status(student_id, course_id, cursor=cursor)
    # Preserve legacy keys used by existing callers/tests.
    result = {
        "eligible": bool(status.get("eligible")),
        "reason": status.get("reason", ""),
    }
    if status.get("course") is not None:
        result["course"] = status["course"]
    for key in ("total_topics", "completed_topics", "progress_pct",
                "completion_pct_required", "remaining_topics", "remaining_count",
                "all_topics_passed", "exam_paper"):
        if key in status:
            result[key] = status[key]
    return result


# -------------------------------------------------------------
# FINAL EXAM ATTEMPTS, AI SUGGESTIONS & TEACHER APPROVAL
# -------------------------------------------------------------

EXAM_PASS_MARKS = 40.0


def _exam_for_student_submission(cursor, paper_id: int, student_id: int):
    cursor.execute("""
        SELECT p.id, p.course_id, p.title, p.status, p.total_marks,
               c.title, c.is_active, c.publication_status, p.duration_minutes
        FROM exam_papers p
        JOIN courses c ON c.id = p.course_id
        JOIN enrollments e ON e.course_id = p.course_id AND e.student_id = ?
        WHERE p.id = ? AND p.status = 'published'
          AND c.is_active = 1 AND c.publication_status = 'published'
    """, (student_id, paper_id))
    row = cursor.fetchone()
    if not row:
        raise PermissionError("This Final Exam is not available to you.")
    return row


def _exam_questions_for_eval(cursor, paper_id: int):
    return _exam_questions_rows(cursor, paper_id)


def _exam_eligibility_for_submission(cursor, student_id: int, course_id: int):
    cursor.execute("""
        SELECT c.id, c.title, c.course_type, c.completion_pct_required,
               c.is_active, c.publication_status, e.progress_pct
        FROM courses c
        JOIN enrollments e ON e.course_id = c.id AND e.student_id = ?
        WHERE c.id = ?
    """, (student_id, course_id))
    row = cursor.fetchone()
    if not row:
        return {"eligible": False, "reason": "not_enrolled"}
    course = {
        "id": row[0], "title": row[1], "course_type": row[2],
        "completion_pct_required": row[3], "is_active": row[4],
        "publication_status": row[5], "progress_pct": row[6],
    }
    if not course["is_active"] or course["publication_status"] != "published":
        return {"eligible": False, "reason": "course_unavailable", "course": course}
    details = _course_topic_completion_details(cursor, student_id, course_id)
    total_topics = details["total_topics"]
    if total_topics > 0:
        eligible = details["all_topics_passed"]
        return {
            "eligible": eligible,
            "reason": "" if eligible else "topics_incomplete",
            "course": course,
            "total_topics": total_topics,
            "completed_topics": details["completed_topics"],
            "remaining_topics": details["remaining_topics"],
            "remaining_count": details["remaining_count"],
            "all_topics_passed": details["all_topics_passed"],
        }
    eligible = (course["progress_pct"] or 0) >= course["completion_pct_required"]
    return {
        "eligible": eligible,
        "reason": "" if eligible else "course_incomplete",
        "course": course,
        "total_topics": 0,
        "completed_topics": 0,
        "progress_pct": course["progress_pct"],
        "completion_pct_required": course["completion_pct_required"],
        "remaining_topics": [],
        "remaining_count": 0,
        "all_topics_passed": eligible,
    }


def _exam_next_attempt(cursor, student_id: int, paper_id: int):
    """Resolve the next attempt number and any retake authorization.

    Returns (attempt_no, retake_auth_id_or_None). Raises PermissionError
    with the same messages submit_exam_attempt uses when a new attempt is
    not permitted.
    """
    cursor.execute("""
        SELECT id, attempt_no, status FROM exam_submissions
        WHERE paper_id = ? AND student_id = ?
        ORDER BY attempt_no DESC, id DESC LIMIT 1
    """, (paper_id, student_id))
    latest = cursor.fetchone()
    if latest is None:
        return 1, None
    if latest[2] != "approved":
        raise PermissionError(
            "Your previous Final Exam attempt is still under "
            "review. A retake is only possible after the teacher "
            "approves the result and authorizes a retake."
        )
    cursor.execute("""
        SELECT id FROM exam_retake_authorizations
        WHERE paper_id = ? AND student_id = ?
          AND consumed_submission_id IS NULL
    """, (paper_id, student_id))
    auth = cursor.fetchone()
    if not auth:
        raise PermissionError(
            "A retake of this Final Exam requires explicit teacher "
            "authorization."
        )
    return int(latest[1]) + 1, auth[0]


_EXAM_DEADLINE_GRACE_SECONDS = 120
_EXAM_ANSWER_MAX_CHARS = 20000


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_str(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _parse_utc(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def get_or_create_exam_draft(student_id: int, paper_id: int):
    """Return the student's active timed-session draft for the next attempt.

    Creates the draft (started_at/deadline) on first use so a page refresh
    never resets the timer. Applies the exact same enrollment, eligibility
    and retake-authorization rules as submit_exam_attempt.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        paper = _exam_for_student_submission(cursor, paper_id, student_id)
        course_id = paper[1]
        eligibility = _exam_eligibility_for_submission(
            cursor, student_id, course_id)
        if not eligibility.get("eligible"):
            conn.rollback()
            raise PermissionError(
                "You must complete the course requirements before sitting "
                "the Final Exam."
            )
        attempt_no, _auth = _exam_next_attempt(cursor, student_id, paper_id)
        cursor.execute("""
            SELECT id, attempt_no, started_at, deadline,
                   submitted_submission_id
            FROM exam_attempt_drafts
            WHERE paper_id = ? AND student_id = ? AND attempt_no = ?
        """, (paper_id, student_id, attempt_no))
        row = cursor.fetchone()
        if row:
            if row[4] is not None:
                conn.rollback()
                raise PermissionError(
                    "This exam attempt was already submitted.")
            draft = {
                "id": row[0], "paper_id": paper_id, "student_id": student_id,
                "attempt_no": row[1], "started_at": row[2],
                "deadline": row[3], "submitted_submission_id": row[4],
                "duration_minutes": int(paper[8] or 180),
            }
        else:
            duration = int(paper[8] or 180)
            now = _utc_now()
            deadline = now + timedelta(minutes=duration)
            cursor.execute("""
                INSERT INTO exam_attempt_drafts
                    (paper_id, student_id, attempt_no, started_at, deadline)
                VALUES (?, ?, ?, ?, ?)
            """, (paper_id, student_id, attempt_no,
                  _utc_str(now), _utc_str(deadline)))
            draft = {
                "id": cursor.lastrowid, "paper_id": paper_id,
                "student_id": student_id, "attempt_no": attempt_no,
                "started_at": _utc_str(now), "deadline": _utc_str(deadline),
                "submitted_submission_id": None,
                "duration_minutes": duration,
            }
            cursor.execute("""
                UPDATE exam_attempt_drafts SET updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (draft["id"],))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return draft


def get_exam_draft(student_id: int, paper_id: int, attempt_no: int):
    """Draft + autosaved answers for one attempt (student-scoped)."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT id, started_at, deadline, submitted_submission_id
            FROM exam_attempt_drafts
            WHERE paper_id = ? AND student_id = ? AND attempt_no = ?
        """, (paper_id, student_id, attempt_no)).fetchone()
        if not row:
            return None
        answers = {}
        for qid, text, marked in cursor.execute("""
            SELECT question_id, answer_text, marked_for_review
            FROM exam_draft_answers WHERE draft_id = ?
        """, (row[0],)).fetchall():
            answers[qid] = {"answer": text, "marked": bool(marked)}
        return {
            "id": row[0], "started_at": row[1], "deadline": row[2],
            "submitted_submission_id": row[3], "answers": answers,
        }
    finally:
        conn.close()


def save_exam_draft_answers(student_id: int, paper_id: int, attempt_no: int,
                            answers: dict):
    """Autosave answers for an active draft. answers maps question_id to
    either an answer string or {"answer": str, "marked": bool}."""
    if not isinstance(answers, dict):
        raise ValueError("Answers must be an object.")
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute("""
            SELECT id, deadline, submitted_submission_id
            FROM exam_attempt_drafts
            WHERE paper_id = ? AND student_id = ? AND attempt_no = ?
        """, (paper_id, student_id, attempt_no)).fetchone()
        if not row:
            conn.rollback()
            raise PermissionError("No active exam session for this attempt.")
        draft_id, deadline_raw, submitted = row
        if submitted is not None:
            conn.rollback()
            raise PermissionError("This exam attempt was already submitted.")
        deadline = _parse_utc(deadline_raw)
        if deadline and _utc_now() > deadline + timedelta(
                seconds=_EXAM_DEADLINE_GRACE_SECONDS):
            conn.rollback()
            raise PermissionError("The exam time has expired.")
        valid_qids = {r[0] for r in cursor.execute(
            "SELECT id FROM exam_questions WHERE paper_id = ?",
            (paper_id,)).fetchall()}
        saved = 0
        now_str = _utc_str(_utc_now())
        for key, value in answers.items():
            try:
                qid = int(key)
            except (TypeError, ValueError):
                continue
            if qid not in valid_qids:
                continue
            if isinstance(value, dict):
                text = str(value.get("answer") or "")
                marked = 1 if value.get("marked") else 0
            else:
                text = str(value or "")
                marked = None
            text = text.strip()[:_EXAM_ANSWER_MAX_CHARS]
            if marked is None:
                cursor.execute("""
                    INSERT INTO exam_draft_answers
                        (draft_id, question_id, answer_text, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(draft_id, question_id) DO UPDATE SET
                        answer_text = excluded.answer_text,
                        updated_at = excluded.updated_at
                """, (draft_id, qid, text, now_str))
            else:
                cursor.execute("""
                    INSERT INTO exam_draft_answers
                        (draft_id, question_id, answer_text,
                         marked_for_review, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(draft_id, question_id) DO UPDATE SET
                        answer_text = excluded.answer_text,
                        marked_for_review = excluded.marked_for_review,
                        updated_at = excluded.updated_at
                """, (draft_id, qid, text, marked, now_str))
            saved += 1
        cursor.execute("""
            UPDATE exam_attempt_drafts SET updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (draft_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"saved": saved, "server_time": now_str}


def submit_exam_attempt(student_id: int, paper_id: int, answers: dict):
    """Submit a student's Final Exam answers once per attempt.

    answers: {question_id: answer_text} — missing questions are stored as
    unanswered (early submission is allowed). If a timed draft exists for
    the attempt, the server-side deadline is enforced. Returns submission id.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        paper = _exam_for_student_submission(cursor, paper_id, student_id)
        eligibility = _exam_eligibility_for_submission(
            cursor, student_id, paper[1])
        if not eligibility.get("eligible"):
            conn.rollback()
            raise PermissionError(
                "You must complete the course requirements before sitting "
                "the Final Exam."
            )
        attempt_no, retake_auth_id = _exam_next_attempt(
            cursor, student_id, paper_id)
        # Server-side deadline: a timed draft whose deadline plus grace has
        # passed cannot be submitted late.
        draft_row = cursor.execute("""
            SELECT id, deadline, submitted_submission_id
            FROM exam_attempt_drafts
            WHERE paper_id = ? AND student_id = ? AND attempt_no = ?
        """, (paper_id, student_id, attempt_no)).fetchone()
        if draft_row and draft_row[2] is None:
            deadline = _parse_utc(draft_row[1])
            if deadline and _utc_now() > deadline + timedelta(
                    seconds=_EXAM_DEADLINE_GRACE_SECONDS):
                # Grace fully expired. Autosaved answers are frozen at this
                # point (save_exam_draft_answers rejects post-grace writes),
                # so submit exactly what was saved. This guarantees the
                # attempt reaches a reviewable terminal state instead of
                # remaining an unsubmitted draft forever, and preserves the
                # student's latest valid work. Caller-supplied answers are
                # ignored here so post-expiry typing can never leak in.
                frozen = {}
                for _qid, _text in cursor.execute("""
                    SELECT question_id, answer_text
                    FROM exam_draft_answers WHERE draft_id = ?
                """, (draft_row[0],)).fetchall():
                    frozen[_qid] = _text
                answers = frozen

        questions = _exam_questions_for_eval(cursor, paper_id)
        if not questions:
            conn.rollback()
            raise ValueError("This Final Exam has no questions.")
        valid_qids = {q["id"] for q in questions}
        if not isinstance(answers, dict):
            conn.rollback()
            raise ValueError("Answers must be provided for the exam.")
        given_qids = {
            int(k) for k in answers if str(k).lstrip("-").isdigit()}
        unknown = given_qids - valid_qids
        if unknown:
            conn.rollback()
            raise ValueError("Answers contain unknown questions.")
        clean_answers = {}
        for qid in valid_qids:
            clean_answers[qid] = str(
                answers.get(qid, answers.get(str(qid), "")) or "").strip()

        cursor.execute("""
            INSERT INTO exam_submissions
                (paper_id, student_id, attempt_no)
            VALUES (?, ?, ?)
        """, (paper_id, student_id, attempt_no))
        submission_id = cursor.lastrowid
        if draft_row:
            cursor.execute("""
                UPDATE exam_attempt_drafts
                SET submitted_submission_id = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND submitted_submission_id IS NULL
            """, (submission_id, draft_row[0]))
        if retake_auth_id is not None:
            cursor.execute("""
                UPDATE exam_retake_authorizations
                SET consumed_submission_id = ?
                WHERE id = ?
            """, (submission_id, retake_auth_id))
        # Link any pre-submit session signals to this attempt.
        cursor.execute("""
            UPDATE exam_proctoring_events
            SET submission_id = ?
            WHERE student_id = ? AND paper_id = ?
              AND submission_id IS NULL
        """, (submission_id, student_id, paper_id))
        for q in questions:
            cursor.execute("""
                INSERT INTO exam_submission_answers
                    (submission_id, question_id, student_answer)
                VALUES (?, ?, ?)
            """, (submission_id, q["id"], clean_answers[q["id"]]))

        cursor.execute("""
            SELECT p.teacher_id, s.name, c.title
            FROM exam_papers p
            JOIN students s ON s.id = ?
            JOIN courses c ON c.id = p.course_id
            WHERE p.id = ?
        """, (student_id, paper_id))
        info = cursor.fetchone()
        if info and info[0]:
            _insert_teacher_notification(
                cursor, info[0], "exam_submitted",
                f"Final Exam submission: {info[2]}",
                f"{info[1]} submitted the Final Exam for \"{info[2]}\".")
        _insert_admin_notification(
            cursor, "exam_submitted",
            f"Final Exam submitted: {info[2] if info else paper[2]}",
            f"{info[1] if info else 'A student'} submitted a Final Exam "
            f"attempt.",
            actor_type="student",
            actor_name=info[1] if info else "",
            related_student_id=student_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    _evaluate_exam_submission(submission_id)
    return submission_id


def _evaluate_exam_submission(submission_id: int):
    """Attach deterministic/AI suggested marks to a locked submission."""
    from utils import exam_eval

    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT paper_id, status FROM exam_submissions WHERE id = ?
        """, (submission_id,))
        sub = cursor.fetchone()
        if not sub or sub[1] == "approved":
            return
        questions = _exam_questions_rows(cursor, sub[0])
        cursor.execute("""
            SELECT question_id, student_answer
            FROM exam_submission_answers WHERE submission_id = ?
        """, (submission_id,))
        answers = {r[0]: r[1] for r in cursor.fetchall()}
        evaluation = exam_eval.evaluate_exam_attempt(questions, answers)

        for qid, result in evaluation["results"].items():
            cursor.execute("""
                UPDATE exam_submission_answers
                SET ai_suggested_marks = ?, eval_status = ?,
                    eval_confidence = ?, eval_detail = ?
                WHERE submission_id = ? AND question_id = ?
            """, (
                result.get("suggested_marks"), result.get("status"),
                result.get("confidence"), result.get("detail"),
                submission_id, qid))
        cursor.execute("""
            UPDATE exam_submissions
            SET status = 'evaluated', evaluated_at = CURRENT_TIMESTAMP,
                eval_model = ?, eval_error = ?
            WHERE id = ? AND status != 'approved'
        """, (evaluation.get("eval_model"), evaluation.get("eval_error"),
              submission_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_student_exam_submission(student_id: int, paper_id: int):
    """Student-visible Final Exam result.

    Questions must already be fetched via get_published_exam_for_student.
    Marks/feedback are returned only after teacher approval.
    """
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, attempt_no, status, total_awarded, total_max,
                   percentage, result, feedback, submitted_at, evaluated_at,
                   approved_at
            FROM exam_submissions
            WHERE paper_id = ? AND student_id = ?
            ORDER BY attempt_no DESC, id DESC LIMIT 1
        """, (paper_id, student_id))
        sub = cursor.fetchone()
        if not sub:
            return None
        approved = sub[2] == "approved"
        answers = {}
        cursor.execute("""
            SELECT a.question_id, a.student_answer, a.awarded_marks,
                   a.teacher_note, a.eval_detail, q.prompt, q.qtype, q.marks,
                   q.options_json
            FROM exam_submission_answers a
            JOIN exam_questions q ON q.id = a.question_id
            WHERE a.submission_id = ?
            ORDER BY q.position, q.id
        """, (sub[0],))
        for r in cursor.fetchall():
            answers[r[0]] = {
                "question_id": r[0],
                "student_answer": r[1],
                "awarded_marks": r[2] if approved else None,
                "teacher_note": r[3] if approved else None,
                "eval_detail": r[4] if approved else None,
                "prompt": r[5], "qtype": r[6], "marks": r[7],
                "options": json.loads(r[8]) if r[8] else None,
            }
        return {
            "id": sub[0], "attempt_no": sub[1], "status": sub[2],
            "total_awarded": sub[3] if approved else None,
            "total_max": sub[4] if approved else None,
            "percentage": sub[5] if approved else None,
            "result": sub[6] if approved else None,
            "feedback": sub[7] if approved else None,
            "submitted_at": sub[8], "evaluated_at": sub[9],
            "approved_at": sub[10],
            "answers": answers,
        }
    finally:
        conn.close()


def get_teacher_exam_submissions(teacher_id: int):
    """Final Exam submissions for papers the teacher may manage."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT es.id, es.paper_id, es.student_id, s.name, s.avatar,
                   es.attempt_no, es.status, es.total_awarded, es.total_max,
                   es.percentage, es.result, es.submitted_at, es.evaluated_at,
                   es.approved_at, p.title, p.course_id, c.title
            FROM exam_submissions es
            JOIN exam_papers p ON p.id = es.paper_id
            JOIN courses c ON c.id = p.course_id
            JOIN students s ON s.id = es.student_id
            ORDER BY es.id DESC
        """)
        rows = cursor.fetchall()
    finally:
        conn.close()

    out = []
    for r in rows:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _assert_exam_teacher(cursor, teacher_id, r[1])
        except PermissionError:
            continue
        finally:
            conn.close()
        out.append({
            "submission_id": r[0], "paper_id": r[1], "student_id": r[2],
            "student_name": r[3], "student_avatar": r[4],
            "attempt_no": r[5],
            "status": r[6], "total_awarded": r[7], "total_max": r[8],
            "percentage": r[9], "result": r[10],
            "submitted_at": r[11], "evaluated_at": r[12], "approved_at": r[13],
            "paper_title": r[14], "course_id": r[15], "course_title": r[16],
        })
    return out


def get_exam_submission_detail(submission_id: int, teacher_id: int):
    """Teacher-only Final Exam review detail, including answer keys and AI
    suggestions."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT es.id, es.paper_id, es.student_id, s.name,
                   es.attempt_no, es.status, es.total_awarded, es.total_max,
                   es.percentage, es.result, es.feedback, es.eval_model,
                   es.eval_error, es.submitted_at, es.evaluated_at,
                   es.approved_at
            FROM exam_submissions es
            JOIN students s ON s.id = es.student_id
            WHERE es.id = ?
        """, (submission_id,))
        sub = cursor.fetchone()
        if not sub:
            raise PermissionError("The exam submission does not exist.")
        paper_row = _assert_exam_teacher(cursor, teacher_id, sub[1])
        questions = _exam_questions_rows(cursor, sub[1])
        cursor.execute("""
            SELECT question_id, student_answer, awarded_marks, teacher_note,
                   ai_suggested_marks, eval_status, eval_confidence, eval_detail
            FROM exam_submission_answers WHERE submission_id = ?
        """, (submission_id,))
        answer_map = {r[0]: r[1:] for r in cursor.fetchall()}
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    items = []
    for q in questions:
        ans = answer_map.get(q["id"], ("", None, None, None, None, None, None, None))
        items.append({
            **q,
            "student_answer": ans[0],
            "awarded_marks": ans[1],
            "teacher_note": ans[2],
            "ai_suggested_marks": ans[3],
            "eval_status": ans[4],
            "eval_confidence": ans[5],
            "eval_detail": ans[6],
        })
    return {
        "submission_id": sub[0], "paper_id": sub[1], "student_id": sub[2],
        "student_name": sub[3], "attempt_no": sub[4], "status": sub[5],
        "total_awarded": sub[6], "total_max": sub[7], "percentage": sub[8],
        "result": sub[9], "feedback": sub[10], "eval_model": sub[11],
        "eval_error": sub[12], "submitted_at": sub[13], "evaluated_at": sub[14],
        "approved_at": sub[15], "course_id": paper_row[0],
        "course_type": paper_row[1], "program_code": paper_row[2],
        "questions": items,
    }


def approve_exam_submission(
    submission_id: int,
    teacher_id: int,
    marks_map: dict,
    feedback: str = "",
    notes_map: dict | None = None,
    override_reason: str = "",
    final_result: str | None = None,
):
    """Approve a teacher-reviewed Final Exam result (atomic).

    Teacher may correct/override marks; overrides are recorded with a reason.
    Teacher makes final PASS/FAIL decision (default follows 40/70 rule).
    Certificate is NOT auto-issued; separate teacher certificate approval required.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT es.id, es.paper_id, es.status, es.student_id
            FROM exam_submissions es WHERE es.id = ?
        """, (submission_id,))
        sub = cursor.fetchone()
        if not sub:
            raise PermissionError("The exam submission does not exist.")
        if sub[2] == "approved":
            raise PermissionError("This Final Exam result is already approved.")
        paper_row = _assert_exam_teacher(cursor, teacher_id, sub[1])
        student_id = sub[3]
        course_id = paper_row[0]

        questions = _exam_questions_rows(cursor, sub[1])
        qmarks = {q["id"]: q["marks"] for q in questions}
        if not isinstance(marks_map, dict) or set(
                int(k) for k in marks_map if str(k).lstrip("-").isdigit()
        ) != set(qmarks):
            raise ValueError("Marks must be provided for every exam question.")
        awarded = {}
        for qid, marks in marks_map.items():
            qid_int = int(qid)
            if qid_int not in qmarks:
                raise ValueError("Marks contain an unknown question.")
            if not isinstance(marks, (int, float)) or isinstance(marks, bool):
                raise ValueError("Marks must be numbers.")
            if marks < 0 or marks > qmarks[qid_int]:
                raise ValueError(
                    f"Marks for a question must be between 0 and {qmarks[qid_int]}."
                )
            awarded[qid_int] = float(marks)

        cursor.execute("""
            SELECT question_id, ai_suggested_marks
            FROM exam_submission_answers WHERE submission_id = ?
        """, (submission_id,))
        suggested_map = {int(r[0]): r[1] for r in cursor.fetchall()}
        override_reason = str(override_reason or "").strip()
        overridden_qids = []
        for qid, mark in awarded.items():
            suggested = suggested_map.get(qid)
            if suggested is not None and abs(float(mark) - float(suggested)) > 0.001:
                overridden_qids.append(qid)
        if overridden_qids and not override_reason:
            override_reason = "Teacher adjusted AI-suggested marks after review."

        total_max = float(sum(qmarks.values()) or EXAM_TOTAL_MARKS)
        total_awarded = round(sum(awarded.values()), 2)
        percentage = round((total_awarded / total_max) * 100, 2) if total_max else 0.0
        computed_result = "PASS" if total_awarded >= EXAM_PASS_MARKS else "FAIL"
        normalized_final = str(final_result or "").strip().upper()
        if normalized_final and normalized_final not in ("PASS", "FAIL"):
            raise ValueError("Final result must be PASS or FAIL.")
        if normalized_final == "PASS" and total_awarded < EXAM_PASS_MARKS:
            raise ValueError("PASS requires at least 40/70 marks.")
        if normalized_final == "FAIL" and total_awarded >= EXAM_PASS_MARKS and not override_reason:
            raise ValueError("Provide a reason when overriding a passing score to FAIL.")
        result = normalized_final or computed_result

        notes = notes_map or {}
        for qid, marks in awarded.items():
            note = str(notes.get(str(qid), notes.get(qid, "")) or "").strip()
            if qid in overridden_qids and override_reason and "override reason:" not in note.lower():
                note = (note + (" " if note else "") + f"[Override reason: {override_reason}]").strip()
            cursor.execute("""
                UPDATE exam_submission_answers
                SET awarded_marks = ?, teacher_note = ?
                WHERE submission_id = ? AND question_id = ?
            """, (marks, note or None, submission_id, qid))

        fb_parts = []
        fb = (feedback or "").strip()
        if fb:
            fb_parts.append(fb)
        if override_reason:
            fb_parts.append(f"Override reason: {override_reason}")
        if result != computed_result:
            fb_parts.append(f"Final decision override: {result} (marks-based recommendation: {computed_result})")
        feedback_to_store = "\n".join(fb_parts).strip() or None

        cursor.execute("""
            UPDATE exam_submissions
            SET status = 'approved', total_awarded = ?, total_max = ?,
                percentage = ?, result = ?, feedback = ?,
                approved_at = CURRENT_TIMESTAMP, approved_by = ?
            WHERE id = ?
        """, (total_awarded, total_max, percentage, result,
              feedback_to_store, teacher_id, submission_id))

        cursor.execute("""
            SELECT p.title, c.title, s.name
            FROM exam_papers p
            JOIN courses c ON c.id = p.course_id
            JOIN students s ON s.id = ?
            WHERE p.id = ?
        """, (student_id, sub[1]))
        info = cursor.fetchone()
        paper_title = info[0] if info else "Final Exam"
        course_title = info[1] if info else ""
        student_name = info[2] if info else ""
        cursor.execute("SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        teacher_row = cursor.fetchone()
        teacher_name = teacher_row[0] if teacher_row else ""
        student_message = (
            f"Your Final Exam for {course_title} was approved: "
            f"{total_awarded}/{total_max} marks ({percentage}%). Result: {result}."
            + (f" Feedback: {fb[:300]}" if fb else "")
            + (" Certificate is eligible and pending separate teacher certificate approval." if result == "PASS" else ""))
        _insert_notification(
            cursor, student_id, "exam_result_approved",
            f"Final Exam result: {result}", student_message)
        if result == "PASS":
            _insert_notification(
                cursor, student_id, "certificate_eligible",
                "Certificate eligible (approval pending)",
                f"You passed {course_title} ({total_awarded}/{total_max}, {percentage}%). Your certificate requires separate teacher certificate approval before it can be issued/downloaded.")
            _fanout_parent_notifications(
                cursor, student_id, "certificate_eligible",
                "Certificate eligible (approval pending)",
                f"{student_name} passed {course_title} ({total_awarded}/{total_max}, {percentage}%). Certificate is eligible and pending teacher approval.")
        _fanout_parent_notifications(
            cursor, student_id, "exam_result_approved",
            f"{student_name}'s Final Exam result: {result}",
            student_message)
        _insert_admin_notification(
            cursor, "exam_result_approved",
            f"Final Exam approved: {paper_title}",
            f"{student_name}'s Final Exam result was approved: "
            f"{total_awarded}/{total_max} marks ({result}).",
            actor_type="teacher", actor_name=teacher_name,
            related_student_id=student_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    try:
        from utils.notification_dispatch import notify_parents_post_commit
        notify_parents_post_commit(
            student_id, "exam_result_approved",
            f"Final Exam result: {result}", student_message)
    except Exception:
        pass
    # No auto-certificate issuance. Separate teacher certificate approval is required.


def authorize_exam_retake(submission_id: int, teacher_id: int):
    """Authorize one retake of an approved Final Exam submission.

    Only the teacher who may manage the paper's course can authorize, the
    referenced submission must be teacher-approved, and at most one active
    (unconsumed) authorization may exist per student+paper. Returns the
    authorization id. Previous submissions are never modified.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT es.id, es.paper_id, es.student_id, es.status,
                   es.attempt_no
            FROM exam_submissions es WHERE es.id = ?
        """, (submission_id,))
        sub = cursor.fetchone()
        if not sub:
            raise PermissionError("The exam submission does not exist.")
        if sub[3] != "approved":
            raise ValueError(
                "A retake can only be authorized after the result is "
                "teacher-approved.")
        paper_row = _assert_exam_teacher(cursor, teacher_id, sub[1])
        cursor.execute("""
            SELECT id FROM exam_retake_authorizations
            WHERE paper_id = ? AND student_id = ?
              AND consumed_submission_id IS NULL
        """, (sub[1], sub[2]))
        if cursor.fetchone():
            raise PermissionError(
                "A retake is already authorized for this student.")
        cursor.execute("""
            INSERT INTO exam_retake_authorizations
                (paper_id, student_id, submission_id, authorized_by)
            VALUES (?, ?, ?, ?)
        """, (sub[1], sub[2], submission_id, teacher_id))
        auth_id = cursor.lastrowid
        cursor.execute("""
            SELECT s.name, c.title FROM students s, courses c
            WHERE s.id = ? AND c.id = ?
        """, (sub[2], paper_row[0]))
        student_name, course_title = cursor.fetchone()
        cursor.execute("SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        teacher_name = cursor.fetchone()[0]
        _insert_notification(
            cursor, sub[2], "exam_retake_authorized",
            "Final Exam retake authorized",
            f"Your teacher authorized a retake of the Final Exam for "
            f"{course_title} (attempt {int(sub[4]) + 1}). "
            f"Your previous result is preserved.")
        _insert_admin_notification(
            cursor, "exam_retake_authorized",
            "Final Exam retake authorized",
            f"{teacher_name} authorized a Final Exam retake for "
            f"{student_name}.",
            actor_type="teacher", actor_name=teacher_name,
            related_student_id=sub[2])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return auth_id


def get_student_final_exam_overview(student_id: int) -> list[dict]:
    """Summarize course-specific Final Exam status for a student dashboard."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.title, c.icon, c.completion_pct_required, e.progress_pct
            FROM courses c
            JOIN enrollments e ON e.course_id = c.id
            WHERE e.student_id = ? AND c.is_active = 1
              AND c.publication_status = 'published'
            ORDER BY c.title COLLATE NOCASE
        """, (student_id,))
        courses = cursor.fetchall()
        course_ids = [row[0] for row in courses]
        if not course_ids:
            return []
        placeholders = ",".join("?" for _ in course_ids)

        # Batched eligibility inputs: identical rules to
        # get_course_completion_status / exam_course_eligible, computed for
        # all enrolled courses in a fixed number of set-based queries.
        # For topic courses eligibility == every active topic passed; for
        # legacy courses == enrollment progress_pct >= completion_pct_required.
        topic_rows = cursor.execute(f"""
            SELECT ch.course_id, t.id
            FROM course_topics t
            JOIN course_chapters ch ON ch.id = t.chapter_id
            WHERE ch.course_id IN ({placeholders})
              AND ch.is_active = 1 AND t.is_active = 1
        """, course_ids).fetchall()
        topics_by_course: dict[int, list[int]] = {}
        all_topic_ids = []
        for course_id, topic_id in topic_rows:
            topics_by_course.setdefault(course_id, []).append(topic_id)
            all_topic_ids.append(topic_id)

        passed_topic_ids = set()
        if all_topic_ids:
            topic_placeholders = ",".join("?" for _ in all_topic_ids)
            for topic_id, completed in cursor.execute(f"""
                SELECT topic_id, completed FROM topic_progress
                WHERE student_id = ? AND topic_id IN ({topic_placeholders})
            """, (student_id, *all_topic_ids)).fetchall():
                if completed:
                    passed_topic_ids.add(topic_id)

        paper_rows = cursor.execute(f"""
            SELECT id, course_id, status, total_marks, duration_minutes
            FROM exam_papers
            WHERE course_id IN ({placeholders}) AND status = 'published'
            ORDER BY course_id, id DESC
        """, course_ids).fetchall()
        paper_by_course = {}
        paper_ids = []
        for paper_id, course_id, status, total_marks, duration in paper_rows:
            if course_id not in paper_by_course:
                paper_by_course[course_id] = {
                    "id": paper_id, "status": status,
                    "total_marks": total_marks, "duration_minutes": duration,
                }
                paper_ids.append(paper_id)

        submission_by_paper = {}
        if paper_ids:
            paper_placeholders = ",".join("?" for _ in paper_ids)
            for row in cursor.execute(f"""
                SELECT id, paper_id, attempt_no, status, total_awarded,
                       total_max, percentage, result, approved_at
                FROM exam_submissions
                WHERE paper_id IN ({paper_placeholders}) AND student_id = ?
                ORDER BY paper_id, attempt_no DESC, id DESC
            """, (*paper_ids, student_id)).fetchall():
                if row[1] not in submission_by_paper:
                    submission_by_paper[row[1]] = {
                        "id": row[0], "attempt_no": row[2], "status": row[3],
                        "total_awarded": row[4], "total_max": row[5],
                        "percentage": row[6], "result": row[7],
                        "approved_at": row[8],
                    }

        overview = []
        for course_id, course_title, icon, completion_pct_required, progress_pct in courses:
            course_topic_ids = topics_by_course.get(course_id, [])
            if course_topic_ids:
                eligible = all(
                    topic_id in passed_topic_ids for topic_id in course_topic_ids
                )
                reason = "" if eligible else "topics_incomplete"
            else:
                eligible = (progress_pct or 0) >= completion_pct_required
                reason = "" if eligible else "course_incomplete"

            paper = paper_by_course.get(course_id)
            submission = submission_by_paper.get(paper["id"]) if paper else None
            overview.append({
                "course_id": course_id,
                "course_title": course_title,
                "icon": icon,
                "eligible": bool(eligible),
                "eligibility_reason": reason,
                "paper": paper,
                "submission": submission,
            })
        return overview
    finally:
        conn.close()


def get_admin_final_exam_overview(admin_session: dict) -> dict:
    """Admin-only course/paper/submission/monitoring overview."""
    _require_admin_session(admin_session)
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id, p.course_id, c.title, p.title, p.status,
                   p.total_marks, p.duration_minutes, p.generated_by,
                   p.created_at, p.updated_at
            FROM exam_papers p
            JOIN courses c ON c.id = p.course_id
            ORDER BY p.id DESC
        """)
        papers = [{
            "id": row[0], "course_id": row[1], "course_title": row[2],
            "title": row[3], "status": row[4], "total_marks": row[5],
            "duration_minutes": row[6], "generated_by": row[7],
            "created_at": row[8], "updated_at": row[9],
        } for row in cursor.fetchall()]

        cursor.execute("""
            SELECT es.id, es.paper_id, es.student_id, s.name,
                   es.attempt_no, es.status, es.total_awarded,
                   es.total_max, es.percentage, es.result,
                   es.submitted_at, es.approved_at
            FROM exam_submissions es
            JOIN students s ON s.id = es.student_id
            ORDER BY es.id DESC
        """)
        submissions = [{
            "id": row[0], "paper_id": row[1], "student_id": row[2],
            "student_name": row[3], "attempt_no": row[4], "status": row[5],
            "total_awarded": row[6], "total_max": row[7],
            "percentage": row[8], "result": row[9],
            "submitted_at": row[10], "approved_at": row[11],
        } for row in cursor.fetchall()]

        cursor.execute("""
            SELECT event_type, COUNT(*) FROM exam_proctoring_events
            GROUP BY event_type ORDER BY event_type
        """)
        proctor_counts = {
            row[0]: row[1] for row in cursor.fetchall()
        }
        return {
            "papers": papers,
            "submissions": submissions,
            "proctoring_counts": proctor_counts,
        }
    finally:
        conn.close()


def get_exam_retake_authorization(student_id: int, paper_id: int):
    """The student's active (unconsumed) retake authorization, if any."""
    create_tables()
    conn = get_connection()
    try:
        row = conn.execute("""
            SELECT id, submission_id, authorized_by, authorized_at
            FROM exam_retake_authorizations
            WHERE paper_id = ? AND student_id = ?
              AND consumed_submission_id IS NULL
            ORDER BY id DESC LIMIT 1
        """, (paper_id, student_id)).fetchone()
        if not row:
            return None
        return {"id": row[0], "submission_id": row[1],
                "authorized_by": row[2], "authorized_at": row[3]}
    finally:
        conn.close()


def get_exam_submission_attempts(student_id: int, paper_id: int):
    """All of a student's attempts for a paper, newest first (student-safe:
    marks only after approval, same rule as get_student_exam_submission)."""
    create_tables()
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT id, attempt_no, status, total_awarded, total_max,
                   percentage, result, submitted_at, approved_at
            FROM exam_submissions
            WHERE paper_id = ? AND student_id = ?
            ORDER BY attempt_no DESC, id DESC
        """, (paper_id, student_id)).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        approved = r[2] == "approved"
        out.append({
            "id": r[0], "attempt_no": r[1], "status": r[2],
            "total_awarded": r[3] if approved else None,
            "total_max": r[4] if approved else None,
            "percentage": r[5] if approved else None,
            "result": r[6] if approved else None,
            "submitted_at": r[7], "approved_at": r[8],
        })
    return out


_PROCTORING_EVENT_TYPES = {
    "session_start", "media_granted", "media_denied", "media_error",
    "tab_hidden", "tab_visible", "window_blur", "window_focus",
    "page_exit", "heartbeat", "network_offline", "network_online",
}
_PROCTORING_MAX_EVENTS = 500
_PROCTORING_DETAIL_MAX = 300


def record_exam_proctoring_events(student_id: int, paper_id: int, events: list):
    """Store browser-reported exam session signals for teacher review.

    Events are informational evidence only — they never auto-penalize. Unknown
    event types and oversized batches are dropped, not raised.

    The student must be enrolled in the paper's course, the paper must be
    published on an active published course, and the student must satisfy the
    same server-side exam eligibility used for submission — otherwise a
    PermissionError is raised so signals can never be forged for another
    student or an exam the student cannot sit.
    """
    if not isinstance(events, list) or not events:
        return 0
    create_tables()
    conn = get_connection()
    inserted = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.course_id FROM exam_papers p
            JOIN courses c ON c.id = p.course_id
            WHERE p.id = ? AND p.status = 'published'
              AND c.is_active = 1 AND c.publication_status = 'published'
        """, (paper_id,))
        paper = cursor.fetchone()
        if not paper:
            conn.rollback()
            raise PermissionError("This Final Exam is not available.")
        course_id = paper[0]
        cursor.execute("""
            SELECT 1 FROM enrollments
            WHERE student_id = ? AND course_id = ?
        """, (student_id, course_id))
        if not cursor.fetchone():
            conn.rollback()
            raise PermissionError(
                "Only an enrolled student can record exam session signals.")
        eligibility = _exam_eligibility_for_submission(
            cursor, student_id, course_id)
        if not eligibility.get("eligible"):
            conn.rollback()
            raise PermissionError(
                "Exam session signals require Final Exam eligibility.")
        rows = []
        for event in events[:_PROCTORING_MAX_EVENTS]:
            if not isinstance(event, dict):
                continue
            event_type = str(event.get("type", "")).strip()
            if event_type not in _PROCTORING_EVENT_TYPES:
                continue
            detail = str(event.get("detail", ""))[:_PROCTORING_DETAIL_MAX]
            ts = str(event.get("ts", ""))[:40]
            # submission_id stays NULL until submit_exam_attempt links the
            # signals recorded during this attempt to the new submission.
            rows.append((student_id, paper_id, None, event_type,
                         f"{ts} {detail}".strip()[:_PROCTORING_DETAIL_MAX]))
        if rows:
            cursor.executemany("""
                INSERT INTO exam_proctoring_events
                    (student_id, paper_id, submission_id, event_type, detail)
                VALUES (?, ?, ?, ?, ?)
            """, rows)
            inserted = len(rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return inserted


def get_exam_proctoring_events(student_id: int, paper_id: int, teacher_id: int):
    """Teacher-only view of a student's exam session signals for a paper."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        cursor = conn.cursor()
        _assert_exam_teacher(cursor, teacher_id, paper_id)
        rows = cursor.execute("""
            SELECT event_type, detail, created_at, submission_id
            FROM exam_proctoring_events
            WHERE student_id = ? AND paper_id = ?
            ORDER BY id
        """, (student_id, paper_id)).fetchall()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return [{"event_type": r[0], "detail": r[1], "created_at": r[2],
             "submission_id": r[3]}
            for r in rows]


def get_exam_proctoring_summary(student_id: int, paper_id: int):
    """Student-facing summary of their own recorded session signals."""
    create_tables()
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT event_type, COUNT(*) FROM exam_proctoring_events
            WHERE student_id = ? AND paper_id = ?
            GROUP BY event_type
        """, (student_id, paper_id)).fetchall()
    finally:
        conn.close()
    return {r[0]: r[1] for r in rows}


# Phase 3 proctoring thresholds (approved spec): suspicious signals are
# tab_hidden, window_blur and page_exit only — media_*/heartbeat/network_*
# events are informational and never counted. 2-4 suspicious events propose
# a 10-minute pause review; 5+ propose a retake review. Proposals are
# teacher-facing recommendations only — nothing is applied automatically.
_SUSPICIOUS_PROCTORING_TYPES = {"tab_hidden", "window_blur", "page_exit"}
_PROCTORING_PAUSE_MIN = 2
_PROCTORING_RETAKE_MIN = 5


def count_suspicious_proctoring_events(student_id: int, paper_id: int) -> int:
    """Count suspicious session signals for a student+paper (any caller —
    used by both the student warning path and the teacher review)."""
    create_tables()
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT event_type FROM exam_proctoring_events
            WHERE student_id = ? AND paper_id = ?
        """, (student_id, paper_id)).fetchall()
    finally:
        conn.close()
    return sum(1 for (t,) in rows if t in _SUSPICIOUS_PROCTORING_TYPES)


def get_exam_proctoring_recommendation(student_id: int, paper_id: int,
                                       teacher_id: int):
    """Teacher-only proctoring review recommendation for a submission's
    session signals. Returns a dict; never mutates state and never applies
    any pause/retake automatically — the teacher decides."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        cursor = conn.cursor()
        _assert_exam_teacher(cursor, teacher_id, paper_id)
        suspicious = count_suspicious_proctoring_events(
            student_id, paper_id)
        if suspicious >= _PROCTORING_RETAKE_MIN:
            level = "retake"
            message = (
                f"⚠️ {suspicious} suspicious session signals recorded "
                "(tab switches, focus loss or exits). Proctoring review "
                "recommended — consider whether a retake should be "
                "required. This is a recommendation only; no action has "
                "been taken automatically.")
        elif suspicious >= _PROCTORING_PAUSE_MIN:
            level = "pause"
            message = (
                f"⚠️ {suspicious} suspicious session signals recorded "
                "(tab switches, focus loss or exits). Proctoring review "
                "recommended — consider a 10-minute pause before further "
                "review. This is a recommendation only; no action has "
                "been taken automatically.")
        else:
            level = "none"
            message = ""
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {
        "level": level,
        "suspicious_events": suspicious,
        "message": message,
    }


# Generation cooldown helpers (F1: exam paper generation retries)
_EXAM_GEN_COOLDOWN_SECONDS = 30 * 60


def _exam_gen_on_cooldown(course_id: int, kind: str = "paper") -> bool:
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT failed_at FROM exam_gen_cooldowns
            WHERE course_id = ? AND kind = ?
        """, (course_id, kind))
        row = cursor.fetchone()
        return bool(row) and (time.time() - row[0]) < _EXAM_GEN_COOLDOWN_SECONDS
    finally:
        conn.close()


def _record_exam_gen_failure(course_id: int, kind: str = "paper"):
    create_tables()
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO exam_gen_cooldowns
                (course_id, kind, failed_at) VALUES (?, ?, ?)
            ON CONFLICT(course_id, kind) DO UPDATE SET
                failed_at = excluded.failed_at
        """, (course_id, kind, time.time()))
        conn.commit()
    finally:
        conn.close()


def _clear_exam_gen_cooldown(course_id: int, kind: str = "paper"):
    create_tables()
    conn = get_connection()
    try:
        conn.execute("""
            DELETE FROM exam_gen_cooldowns
            WHERE course_id = ? AND kind = ?
        """, (course_id, kind))
        conn.commit()
    finally:
        conn.close()


def get_student_question_papers(student_id: int):
    """Published (approved) papers for courses the student is enrolled in."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id, p.course_id, c.title, p.topic_label, p.difficulty,
                   p.total_marks, p.created_at,
                   (SELECT COUNT(*) FROM paper_questions q WHERE q.paper_id = p.id)
            FROM question_papers p
            JOIN courses c ON c.id = p.course_id
            JOIN enrollments e ON e.course_id = p.course_id AND e.student_id = ?
            WHERE p.status = 'approved'
            ORDER BY p.id DESC
        """, (student_id,))
        rows = cursor.fetchall()
        papers = [{
            "id": r[0], "course_id": r[1], "course_title": r[2],
            "topic_label": r[3], "difficulty": r[4], "total_marks": r[5],
            "created_at": r[6], "question_count": r[7],
        } for r in rows]
        for paper in papers:
            questions = _paper_questions_rows(cursor, paper["id"])
            for q in questions:
                q.pop("answer_key", None)
                q.pop("model_answer", None)
            paper["questions"] = questions
        return papers
    finally:
        conn.close()


def render_paper_text(paper: dict) -> str:
    """Plain-text rendering of a published paper for student download."""
    lines = [
        paper["course_title"],
        f"Question Paper — {paper['topic_label']} ({paper['difficulty']})",
        f"Total Marks: {paper['total_marks']}   Questions: {len(paper.get('questions', []))}",
        "=" * 60,
        "",
    ]
    for i, q in enumerate(paper.get("questions", []), 1):
        lines.append(f"Q{i}. [{q['qtype'].upper()} — {q['marks']} mark(s)] {q['prompt']}")
        if q.get("options"):
            for opt in q["options"]:
                lines.append(f"    {opt}")
        lines.append("")
    return "\n".join(lines)


# -------------------------------------------------------------
# QUESTION PAPER ANSWER SUBMISSIONS (manual teacher evaluation)
# -------------------------------------------------------------

def _student_safe_questions(questions):
    """Strip answer_key/model_answer — students must never receive them."""
    out = []
    for q in questions:
        safe = dict(q)
        safe.pop("answer_key", None)
        safe.pop("model_answer", None)
        out.append(safe)
    return out


def _paper_for_student(cursor, paper_id, student_id):
    """Return (paper_row, course_id) if the paper is approved and the
    student is enrolled in its course; else raise PermissionError."""
    cursor.execute("""
        SELECT p.id, p.course_id, p.topic_label, p.difficulty, p.total_marks,
               p.status, p.created_at, c.title
        FROM question_papers p
        JOIN courses c ON c.id = p.course_id
        JOIN enrollments e ON e.course_id = p.course_id AND e.student_id = ?
        WHERE p.id = ? AND p.status = 'approved' AND c.is_active = 1
          AND c.publication_status = 'published'
    """, (student_id, paper_id))
    row = cursor.fetchone()
    if not row:
        raise PermissionError("This question paper is not available to you.")
    return row


def submit_paper_answers(student_id: int, paper_id: int, answers: dict):
    """Create a student's answers for an approved paper (one-time only).

    answers: {question_id: answer_text}. Once submitted the paper is locked —
    no editing or resubmission is allowed, regardless of evaluation state.
    Returns the submission id. No XP or marks are touched.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        paper = _paper_for_student(cursor, paper_id, student_id)
        cursor.execute("""
            SELECT id FROM paper_submissions
            WHERE paper_id = ? AND student_id = ?
        """, (paper_id, student_id))
        existing = cursor.fetchone()
        if existing:
            raise PermissionError(
                "You have already submitted this paper. It cannot be "
                "edited or resubmitted."
            )
        cursor.execute("""
            INSERT INTO paper_submissions (paper_id, student_id)
            VALUES (?, ?)
        """, (paper_id, student_id))
        submission_id = cursor.lastrowid

        cursor.execute("""
            SELECT id FROM paper_questions WHERE paper_id = ?
        """, (paper_id,))
        valid_qids = {r[0] for r in cursor.fetchall()}
        if not isinstance(answers, dict) or not answers:
            raise ValueError("At least one answer is required.")
        clean_answers = {}
        for qid, text in answers.items():
            try:
                qid_int = int(qid)
            except (TypeError, ValueError):
                continue
            if qid_int in valid_qids:
                clean_answers[qid_int] = str(text or "").strip()
        if not clean_answers:
            raise ValueError("No valid question answers were provided.")

        for qid, text in clean_answers.items():
            cursor.execute("""
                INSERT INTO paper_submission_answers
                    (submission_id, question_id, student_answer)
                VALUES (?, ?, ?)
                ON CONFLICT(submission_id, question_id) DO UPDATE SET
                    student_answer = excluded.student_answer
            """, (submission_id, qid, text))

        cursor.execute("""
            UPDATE paper_submissions
            SET submitted_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (submission_id,))
        # Notify the paper creator.
        cursor.execute("""
            SELECT p.teacher_id, s.name
            FROM question_papers p
            JOIN students s ON s.id = ?
            WHERE p.id = ?
        """, (student_id, paper_id))
        tinfo = cursor.fetchone()
        if tinfo and tinfo[0]:
            _insert_teacher_notification(
                cursor, tinfo[0], "paper_submitted",
                f"Paper submission: {paper[2]}",
                f"{tinfo[1]} submitted answers for \"{paper[2]}\" "
                f"({paper[7]}).",
                related_paper_id=paper_id,
                related_paper_submission_id=submission_id)
        _fanout_parent_notifications(
            cursor, student_id, "paper_submitted",
            f"{tinfo[1] if tinfo else 'Your child'} submitted a paper",
            f"Submitted answers for \"{paper[2]}\" ({paper[7]}).",
            related_question_paper_id=paper_id)
        _insert_admin_notification(
            cursor, "paper_submitted",
            f"Paper submitted: {paper[2]}",
            f"{tinfo[1] if tinfo else 'A student'} submitted answers for "
            f"\"{paper[2]}\" ({paper[7]}).",
            actor_type="student",
            actor_name=tinfo[1] if tinfo else "",
            related_student_id=student_id,
            related_question_paper_id=paper_id,
            related_submission_id=submission_id)
        conn.commit()
        return submission_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_student_paper_submissions(student_id: int):
    """Approved papers for enrolled courses, each with the student's
    submission state. Marks/feedback are only included once the teacher
    has published ('checked') the evaluation; answer keys are never
    included."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.id, p.course_id, c.title, p.topic_label, p.difficulty,
                   p.total_marks, p.created_at,
                   (SELECT COUNT(*) FROM paper_questions q WHERE q.paper_id = p.id)
            FROM question_papers p
            JOIN courses c ON c.id = p.course_id
            JOIN enrollments e ON e.course_id = p.course_id AND e.student_id = ?
            WHERE p.status = 'approved' AND c.is_active = 1
              AND c.publication_status = 'published'
            ORDER BY p.id DESC
        """, (student_id,))
        papers = [{
            "id": r[0], "course_id": r[1], "course_title": r[2],
            "topic_label": r[3], "difficulty": r[4], "total_marks": r[5],
            "created_at": r[6], "question_count": r[7],
        } for r in cursor.fetchall()]

        for paper in papers:
            questions = _paper_questions_rows(cursor, paper["id"])
            paper["questions"] = _student_safe_questions(questions)
            cursor.execute("""
                SELECT id, status, total_awarded, total_max, feedback,
                       submitted_at, checked_at
                FROM paper_submissions
                WHERE paper_id = ? AND student_id = ?
            """, (paper["id"], student_id))
            sub = cursor.fetchone()
            answers = {}
            if sub:
                cursor.execute("""
                    SELECT a.question_id, a.student_answer, a.awarded_marks,
                           a.teacher_note, q.prompt, q.qtype, q.marks,
                           q.options_json
                    FROM paper_submission_answers a
                    JOIN paper_questions q ON q.id = a.question_id
                    WHERE a.submission_id = ?
                    ORDER BY q.position, q.id
                """, (sub[0],))
                for ar in cursor.fetchall():
                    answers[ar[0]] = {
                        "question_id": ar[0],
                        "student_answer": ar[1],
                        "awarded_marks": ar[2] if sub[1] == "checked" else None,
                        "teacher_note": ar[3] if sub[1] == "checked" else None,
                        "prompt": ar[4], "qtype": ar[5], "marks": ar[6],
                        "options": json.loads(ar[7]) if ar[7] else None,
                    }
            submission = {
                "id": sub[0], "status": sub[1],
                "total_awarded": sub[2] if sub[1] == "checked" else None,
                "total_max": sub[3] if sub[1] == "checked" else None,
                "feedback": sub[4] if sub[1] == "checked" else None,
                "submitted_at": sub[5], "checked_at": sub[6],
            } if sub else None
            if submission and submission["status"] == "checked":
                awarded, maxed = submission["total_awarded"], submission["total_max"]
                if awarded is not None and maxed:
                    pct = round((awarded / maxed) * 100, 2)
                    submission["percentage"] = pct
                    submission["result"] = "PASS" if pct >= 40 else "FAIL"
                else:
                    submission["percentage"] = None
                    submission["result"] = None
            paper["submission"] = submission
            paper["answers"] = answers
        return papers
    finally:
        conn.close()


def get_teacher_paper_submissions(teacher_id: int):
    """All paper submissions for papers in courses this teacher may manage.

    Returns submissions with student names and paper metadata; per-answer
    detail is fetched separately via get_paper_submission_detail.
    """
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT ps.id, ps.paper_id, ps.student_id, s.name, s.avatar,
                   ps.status, ps.total_awarded, ps.total_max, ps.submitted_at,
                   ps.checked_at, p.topic_label, p.difficulty, p.total_marks,
                   c.title, p.course_id
            FROM paper_submissions ps
            JOIN question_papers p ON p.id = ps.paper_id
            JOIN courses c ON c.id = p.course_id
            JOIN students s ON s.id = ps.student_id
            ORDER BY ps.id DESC
        """)
        rows = cursor.fetchall()
    finally:
        conn.close()

    out = []
    for r in rows:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            _assert_paper_teacher(cursor, teacher_id, r[1])
        except PermissionError:
            continue
        finally:
            conn.close()
        out.append({
            "submission_id": r[0], "paper_id": r[1], "student_id": r[2],
            "student_name": r[3], "student_avatar": r[4],
            "status": r[5], "total_awarded": r[6], "total_max": r[7],
            "submitted_at": r[8], "checked_at": r[9],
            "topic_label": r[10], "difficulty": r[11],
            "paper_total_marks": r[12], "course_title": r[13],
            "course_id": r[14],
        })
    return out


def get_paper_submission_detail(submission_id: int, teacher_id: int):
    """Full question-by-question view for teacher evaluation.

    Includes answer_key/model_answer — teacher-only. Permission-checked
    via the paper's course management rights.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT ps.id, ps.paper_id, ps.student_id, s.name,
                   ps.status, ps.total_awarded, ps.total_max, ps.feedback,
                   ps.submitted_at, ps.checked_at
            FROM paper_submissions ps
            JOIN students s ON s.id = ps.student_id
            WHERE ps.id = ?
        """, (submission_id,))
        sub = cursor.fetchone()
        if not sub:
            raise PermissionError("The submission does not exist.")
        paper_row = _assert_paper_teacher(cursor, teacher_id, sub[1])
        questions = _paper_questions_rows(cursor, sub[1])
        cursor.execute("""
            SELECT question_id, student_answer, awarded_marks, teacher_note
            FROM paper_submission_answers WHERE submission_id = ?
        """, (submission_id,))
        answer_map = {r[0]: r[1:] for r in cursor.fetchall()}
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    items = []
    for q in questions:
        ans = answer_map.get(q["id"], ("", None, None))
        items.append({**q, "student_answer": ans[0],
                      "awarded_marks": ans[1], "teacher_note": ans[2]})
    return {
        "submission_id": sub[0], "paper_id": sub[1], "student_id": sub[2],
        "student_name": sub[3], "status": sub[4],
        "total_awarded": sub[5], "total_max": sub[6], "feedback": sub[7],
        "submitted_at": sub[8], "checked_at": sub[9],
        "course_id": paper_row[0], "course_type": paper_row[1],
        "program_code": paper_row[2],
        "questions": items,
    }


def evaluate_paper_submission(
    submission_id: int,
    teacher_id: int,
    marks_map: dict,
    feedback: str = "",
    notes_map: dict | None = None,
):
    """Publish a manual evaluation for a paper submission (atomic).

    marks_map: {question_id: awarded_marks} — every question must be present
    and 0 <= marks <= question.marks; the sum must not exceed the paper's
    total (or the sum of question marks when total_marks is 0).
    Sets status='checked'. Duplicate evaluation is rejected.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT ps.id, ps.paper_id, ps.status, ps.student_id
            FROM paper_submissions ps WHERE ps.id = ?
        """, (submission_id,))
        sub = cursor.fetchone()
        if not sub:
            raise PermissionError("The submission does not exist.")
        if sub[2] == "checked":
            raise PermissionError("This submission has already been evaluated.")
        paper_student_id = sub[3]
        _assert_paper_teacher(cursor, teacher_id, sub[1])

        questions = _paper_questions_rows(cursor, sub[1])
        qmarks = {q["id"]: q["marks"] for q in questions}
        if not isinstance(marks_map, dict) or set(int(k) for k in marks_map) != set(qmarks):
            raise ValueError("Marks must be provided for every question.")
        awarded = {}
        for qid, m in marks_map.items():
            qid_int = int(qid)
            if qid_int not in qmarks:
                raise ValueError("Marks contain an unknown question.")
            if not isinstance(m, (int, float)) or isinstance(m, bool):
                raise ValueError("Marks must be numbers.")
            if m < 0 or m > qmarks[qid_int]:
                raise ValueError(
                    f"Marks for a question must be between 0 and {qmarks[qid_int]}."
                )
            awarded[qid_int] = float(m)

        cursor.execute("""
            SELECT total_marks FROM question_papers WHERE id = ?
        """, (sub[1],))
        paper_total = cursor.fetchone()[0]
        max_total = paper_total if paper_total and paper_total > 0 else sum(qmarks.values())
        total_awarded = round(sum(awarded.values()), 2)
        if total_awarded > max_total:
            raise ValueError(
                f"Total awarded marks ({total_awarded}) exceed the paper total ({max_total})."
            )

        notes = notes_map or {}
        for qid, marks in awarded.items():
            note = notes.get(str(qid), notes.get(qid, ""))
            cursor.execute("""
                UPDATE paper_submission_answers
                SET awarded_marks = ?, teacher_note = ?
                WHERE submission_id = ? AND question_id = ?
            """, (marks, str(note or "").strip() or None, submission_id, qid))

        cursor.execute("""
            UPDATE paper_submissions
            SET status = 'checked', total_awarded = ?, total_max = ?,
                feedback = ?, checked_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (total_awarded, float(max_total), (feedback or "").strip() or None,
              submission_id))
        cursor.execute("""
            SELECT p.topic_label, c.title
            FROM question_papers p JOIN courses c ON c.id = p.course_id
            WHERE p.id = ?
        """, (sub[1],))
        pinfo = cursor.fetchone()
        cursor.execute(
            "SELECT name FROM students WHERE id = ?", (paper_student_id,))
        _sn = cursor.fetchone()
        student_name = _sn[0] if _sn else ""
        cursor.execute(
            "SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        _tn = cursor.fetchone()
        teacher_name = _tn[0] if _tn else ""
        fb = (feedback or "").strip()
        result = "PASS" if total_awarded >= float(max_total) * 0.5 else "FAIL"
        checked_title = (
            f"Paper evaluated: {pinfo[0] if pinfo else 'Question Paper'}")
        student_message = (
            f"Your {pinfo[1] if pinfo else ''} paper submission scored "
            f"{total_awarded}/{float(max_total)} marks."
            + (f" Feedback: {fb[:300]}" if fb else ""))
        checked_message = student_message + f" Result: {result}."
        _insert_notification(
            cursor, paper_student_id, "paper_checked",
            checked_title, student_message,
            related_question_paper_id=sub[1])
        _fanout_parent_notifications(
            cursor, paper_student_id, "paper_checked",
            checked_title, checked_message,
            related_question_paper_id=sub[1])
        _insert_admin_notification(
            cursor, "paper_checked", checked_title,
            f"{student_name}'s paper submission was checked: "
            f"{total_awarded}/{float(max_total)} marks ({result}).",
            actor_type="teacher", actor_name=teacher_name,
            related_student_id=paper_student_id,
            related_question_paper_id=sub[1],
            related_submission_id=submission_id)
        conn.commit()
        try:
            from utils.notification_dispatch import notify_parents_post_commit
            notify_parents_post_commit(
                paper_student_id, "paper_checked", checked_title, checked_message)
        except Exception:
            pass
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# AI TEACHER ASSISTANT (verified data only, permission-scoped)
# -------------------------------------------------------------

_TRACK_TO_CATEGORY_KEYWORDS = {
    "python": ("python", "programming"),
    "machine learning": ("machine learning",),
    "deep learning": ("deep learning",),
    "generative ai": ("generative ai",),
    "llm": ("generative ai", "deep learning"),
    "computer vision": ("deep learning", "vision"),
    "mlops": ("engineering", "mlops"),
}


def _track_matches_course(track_topic, course_category, course_title):
    topic = (track_topic or "").lower()
    haystack = f"{course_category or ''} {course_title or ''}".lower()
    for key, keywords in _TRACK_TO_CATEGORY_KEYWORDS.items():
        if key in topic:
            return any(k in haystack for k in keywords)
    return False


def get_teacher_assistant_summary(teacher_id: int):
    """Verified, permission-scoped insights for the signed-in teacher.

    Returns course stats, struggling students, difficult diagnostic topics
    (with mapping certainty) and pending-evaluation counts. No emails.
    """
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.id, c.title, c.course_type, c.category
            FROM courses c
            WHERE (
                (
                    c.teacher_id = ?
                    AND (
                        c.course_type != 'academic'
                        OR EXISTS (
                            SELECT 1 FROM teacher_program_permissions p
                            WHERE p.teacher_id = c.teacher_id
                              AND p.program_code = c.program_code
                        )
                    )
                )
                OR EXISTS (
                    SELECT 1 FROM teacher_course_permissions permission
                    WHERE permission.teacher_id = ? AND permission.course_id = c.id
                )
            )
        """, (teacher_id, teacher_id))
        course_rows = cursor.fetchall()
        course_ids = [r[0] for r in course_rows]
        if not course_ids:
            return {"courses": [], "struggling_students": [],
                    "difficult_topics": [], "pending_evaluations": 0,
                    "course_quizzes": [], "platform_diagnostics": {"tracks": []},
                    "insufficient_data": True,
                    "insufficient_reason": "No courses are assigned to your account yet."}
        placeholders = ",".join("?" for _ in course_ids)
        course_map = {r[0]: {"id": r[0], "title": r[1], "type": r[2],
                             "category": r[3]} for r in course_rows}

        cursor.execute(f"""
            SELECT e.student_id, e.course_id, s.name, s.avatar
            FROM enrollments e
            JOIN students s ON s.id = e.student_id
            WHERE e.course_id IN ({placeholders})
        """, course_ids)
        enroll_rows = cursor.fetchall()
        student_ids = sorted({r[0] for r in enroll_rows})

        progress = {}
        for sid, cid, pct in _iter_enrollment_progress(cursor, course_ids):
            progress[(sid, cid)] = pct

        cursor.execute(f"""
            SELECT sub.student_id, COUNT(*)
            FROM submissions sub
            JOIN assignments a ON a.id = sub.assignment_id
            WHERE a.course_id IN ({placeholders})
              AND sub.submission_status != 'Graded'
            GROUP BY sub.student_id
        """, course_ids)
        pending_subs = {r[0]: r[1] for r in cursor.fetchall()}

        cursor.execute(f"""
            SELECT sub.student_id, COUNT(*)
            FROM submissions sub
            JOIN assignments a ON a.id = sub.assignment_id
            WHERE a.course_id IN ({placeholders})
            GROUP BY sub.student_id
        """, course_ids)
        total_subs = {r[0]: r[1] for r in cursor.fetchall()}

        # Course-scoped topic quiz attempts. The chain
        # attempts -> topic_quizzes -> course_topics -> course_chapters -> courses
        # gives an exact course_id for every attempt — no guessing.
        course_quiz_rows = []
        if student_ids:
            s_placeholders = ",".join("?" for _ in student_ids)
            cursor.execute(f"""
                SELECT a.student_id, ch.course_id, t.id, t.title,
                       q.passing_pct, a.percentage, a.passed
                FROM topic_quiz_attempts a
                JOIN topic_quizzes q ON q.id = a.quiz_id
                JOIN course_topics t ON t.id = q.topic_id
                JOIN course_chapters ch ON ch.id = t.chapter_id
                WHERE ch.course_id IN ({placeholders})
                  AND a.student_id IN ({s_placeholders})
            """, course_ids + student_ids)
            course_quiz_rows = cursor.fetchall()

        assess_stats = {}
        weak_counts = {}
        if student_ids:
            s_placeholders = ",".join("?" for _ in student_ids)
            cursor.execute(f"""
                SELECT student_id, topic, percentage, weak_areas
                FROM assessments WHERE student_id IN ({s_placeholders})
            """, student_ids)
            for sid, topic, pct, weak in cursor.fetchall():
                key = (sid, topic or "General")
                rec = assess_stats.setdefault(key, {"n": 0, "pct_sum": 0.0})
                rec["n"] += 1
                rec["pct_sum"] += pct or 0
                for area in (weak or "").split(","):
                    area = area.strip()
                    if area and area != "None! Complete Mastery.":
                        weak_counts[area] = weak_counts.get(area, 0) + 1
    finally:
        conn.close()

    courses_out = []
    for cid, meta in course_map.items():
        members = [r for r in enroll_rows if r[1] == cid]
        pcts = [progress.get((r[0], cid), 0) for r in members]
        courses_out.append({
            **meta,
            "enrolled": len(members),
            "avg_progress_pct": round(sum(pcts) / len(pcts), 1) if pcts else 0,
            "completed": sum(1 for p in pcts if p >= 100),
        })

    # ---- Course-scoped topic quiz aggregation (exact course link) ----
    # course_quiz_stats[(sid, cid)] and topic_stats[(cid, topic_id)]
    course_quiz_stats = {}
    topic_stats = {}
    course_quiz_totals = {}
    for sid, cid, topic_id, topic_title, passing_pct, pct, passed in course_quiz_rows:
        pct = pct or 0.0
        key = (sid, cid)
        rec = course_quiz_stats.setdefault(key, {"n": 0, "pct_sum": 0.0})
        rec["n"] += 1
        rec["pct_sum"] += pct
        tkey = (cid, topic_id)
        trec = topic_stats.setdefault(tkey, {
            "course_id": cid, "topic_id": topic_id,
            "topic": topic_title, "passing_pct": passing_pct or 0,
            "attempts": 0, "pct_sum": 0.0, "fails": 0,
        })
        trec["attempts"] += 1
        trec["pct_sum"] += pct
        trec["fails"] += 0 if passed else 1
        crecp = course_quiz_totals.setdefault(cid, {
            "attempts": 0, "pct_sum": 0.0, "students": set(), "passed": 0,
        })
        crecp["attempts"] += 1
        crecp["pct_sum"] += pct
        crecp["students"].add(sid)
        crecp["passed"] += 1 if passed else 0

    course_quizzes = []
    for cid in course_ids:
        meta = course_map[cid]
        tot = course_quiz_totals.get(cid, {
            "attempts": 0, "pct_sum": 0.0, "students": set(), "passed": 0})
        # Weak topics: course topics whose average score is below the
        # quiz's own passing threshold, or with a majority of failures.
        weak = []
        for (wcid, _tid), ts in topic_stats.items():
            if wcid != cid:
                continue
            avg = round(ts["pct_sum"] / ts["attempts"], 1)
            is_weak = (
                (ts["passing_pct"] and avg < ts["passing_pct"])
                or ts["fails"] * 2 >= ts["attempts"]
            )
            if is_weak:
                weak.append({
                    "topic": ts["topic"], "attempts": ts["attempts"],
                    "avg_pct": avg, "fails": ts["fails"],
                    "passing_pct": ts["passing_pct"],
                })
        weak.sort(key=lambda w: (w["avg_pct"], -w["attempts"]))
        course_quizzes.append({
            "course_id": cid, "title": meta["title"],
            "quiz_attempts": tot["attempts"],
            "students_tested": len(tot["students"]),
            "avg_pct": (round(tot["pct_sum"] / tot["attempts"], 1)
                        if tot["attempts"] else None),
            "pass_rate": (round(tot["passed"] * 100 / tot["attempts"], 1)
                          if tot["attempts"] else None),
            "weak_topics": weak[:5],
        })

    # ---- Platform-wide diagnostic arena stats (unscoped, labelled) ----
    track_totals = {}
    for (_sid, track), v in assess_stats.items():
        tr = track_totals.setdefault(track, {"n": 0, "pct_sum": 0.0})
        tr["n"] += v["n"]
        tr["pct_sum"] += v["pct_sum"]
    platform_tracks = sorted(
        ({"track": t, "attempts": v["n"],
          "avg_pct": round(v["pct_sum"] / v["n"], 1)}
         for t, v in track_totals.items()),
        key=lambda x: -x["attempts"])

    student_agg = {}
    for sid, cid, name, avatar in enroll_rows:
        rec = student_agg.setdefault(sid, {
            "student_id": sid, "name": name, "avatar": avatar or "🎓",
            "courses": set(), "progress": [], "pending": 0,
        })
        rec["courses"].add(cid)
        p = progress.get((sid, cid))
        if p is not None:
            rec["progress"].append(p)
    for sid, rec in student_agg.items():
        rec["pending"] = pending_subs.get(sid, 0)
        rec["total_submissions"] = total_subs.get(sid, 0)
        # Course-scoped quiz average comes only from topic_quiz_attempts,
        # which has an exact course link. Platform-wide diagnostic
        # assessments are reported separately and never mixed in.
        course_quiz_vals = [
            v["pct_sum"] / v["n"]
            for (s, _c), v in course_quiz_stats.items() if s == sid
        ]
        rec["quiz_avg"] = (
            round(sum(course_quiz_vals) / len(course_quiz_vals), 1)
            if course_quiz_vals else None
        )
        diag_vals = [
            v["pct_sum"] / v["n"]
            for (s, _t), v in assess_stats.items() if s == sid
        ]
        rec["diagnostic_avg"] = (
            round(sum(diag_vals) / len(diag_vals), 1)
            if diag_vals else None
        )
        avg_prog = round(sum(rec["progress"]) / len(rec["progress"]), 1) if rec["progress"] else 0
        reasons = []
        if avg_prog < 50 and rec["progress"]:
            reasons.append(f"course progress {avg_prog}%")
        if rec["pending"]:
            reasons.append(f"{rec['pending']} submission(s) awaiting review")
        if rec["quiz_avg"] is not None and rec["quiz_avg"] < 50:
            reasons.append(f"course quiz average {rec['quiz_avg']}%")
        if rec["quiz_avg"] is None and rec["diagnostic_avg"] is not None \
                and rec["diagnostic_avg"] < 50:
            reasons.append(
                f"platform diagnostic average {rec['diagnostic_avg']}% (unscoped)")
        rec["avg_progress_pct"] = avg_prog
        rec["attention_reasons"] = reasons
        rec["needs_attention"] = bool(reasons)
        rec["courses"] = sorted(course_map[c]["title"] for c in rec["courses"])
        rec.pop("progress", None)

    struggling = sorted(
        [r for r in student_agg.values() if r["needs_attention"]],
        key=lambda r: (r["avg_progress_pct"], -(r["pending"])),
    )

    # Platform-wide diagnostic weak areas. These come from the Diagnostic
    # Arena, which has no course linkage — they are reported as unscoped
    # and must never be attributed to a specific course by guessing.
    topic_rows = []
    for area, count in sorted(weak_counts.items(), key=lambda kv: -kv[1])[:10]:
        topic_rows.append({
            "area": area, "mentions": count,
            "scope": "platform",
            "mapping": "unscoped",
        })

    pending_evals = sum(pending_subs.values())
    insufficient = not enroll_rows
    return {
        "courses": courses_out,
        "struggling_students": struggling,
        "difficult_topics": topic_rows,
        "course_quizzes": course_quizzes,
        "platform_diagnostics": {
            "tracks": platform_tracks,
            "scope": "platform",
        },
        "pending_evaluations": pending_evals,
        "insufficient_data": insufficient,
        "insufficient_reason": (
            "No students are enrolled in your managed courses yet."
            if insufficient else ""
        ),
    }


# -------------------------------------------------------------
# FACULTY PERFORMANCE ANALYTICS (admin, descriptive only)
# -------------------------------------------------------------

def get_faculty_performance_summary():
    """Descriptive per-program analytics. Academic courses group by
    program_code; legacy/skill courses report under 'General / Open'."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT code, name FROM academic_programs ORDER BY code")
        programs = [r[0] for r in cursor.fetchall()]

        cursor.execute("""
            SELECT c.id, c.title, c.course_type, c.program_code, c.category,
                   c.teacher_id, t.name
            FROM courses c LEFT JOIN teachers t ON t.id = c.teacher_id
            WHERE c.is_active = 1
        """)
        course_rows = cursor.fetchall()

        progress = {}
        for sid, cid, pct in _iter_enrollment_progress(cursor, None):
            progress[(sid, cid)] = pct

        cursor.execute("""
            SELECT e.course_id, e.student_id
            FROM enrollments e
        """)
        enroll_rows = cursor.fetchall()

        cursor.execute("SELECT student_id, program_code FROM student_academic_profiles")
        profile_students = {}
        for sid, pcode in cursor.fetchall():
            if pcode:
                profile_students.setdefault(pcode, set()).add(sid)

        cursor.execute("SELECT student_id, topic, percentage FROM assessments")
        assess_by_student = {}
        for sid, topic, pct in cursor.fetchall():
            assess_by_student.setdefault(sid, []).append(pct or 0)

        cursor.execute("""
            SELECT a.course_id, COUNT(*)
            FROM submissions s JOIN assignments a ON a.id = s.assignment_id
            GROUP BY a.course_id
        """)
        sub_stats = {r[0]: r[1] for r in cursor.fetchall()}
    finally:
        conn.close()

    def bucket_key(row):
        if row[2] == "academic" and row[3]:
            return row[3]
        return "General / Open"

    buckets = {}
    def bucket(prog):
        return buckets.setdefault(prog, {
            "students": set(), "courses": [], "enrollments": 0,
            "progress_sum": 0.0, "progress_n": 0, "completed": 0,
            "quiz_sum": 0.0, "quiz_n": 0,
        })

    course_by_id = {r[0]: r for r in course_rows}
    for cid, sid in enroll_rows:
        course = course_by_id.get(cid)
        if not course:
            continue
        b = bucket(bucket_key(course))
        b["enrollments"] += 1
        b["students"].add(sid)
        pct = progress.get((sid, cid))
        if pct is not None:
            b["progress_sum"] += pct
            b["progress_n"] += 1
            if pct >= 100:
                b["completed"] += 1
        for apct in assess_by_student.get(sid, []):
            b["quiz_sum"] += apct
            b["quiz_n"] += 1

    for row in course_rows:
        cid = row[0]
        b = bucket(bucket_key(row))
        b["courses"].append({
            "id": cid, "title": row[1], "course_type": row[2],
            "category": row[4], "teacher_name": row[6] or "—",
            "enrollments": sum(1 for c, _s in enroll_rows if c == cid),
            "submissions": sub_stats.get(cid, 0),
        })

    out = []
    for prog in programs + ["General / Open"]:
        b = buckets.get(prog) or {
            "students": set(), "courses": [], "enrollments": 0,
            "progress_sum": 0.0, "progress_n": 0, "completed": 0,
            "quiz_sum": 0.0, "quiz_n": 0,
        }
        prof_students = profile_students.get(prog, set()) if prog != "General / Open" else set()
        student_count = len(b["students"] | prof_students)
        out.append({
            "program": prog,
            "students": student_count,
            "courses": b["courses"],
            "enrollments": b["enrollments"],
            "avg_progress_pct": round(b["progress_sum"] / b["progress_n"], 1) if b["progress_n"] else None,
            "completed_enrollments": b["completed"],
            "avg_quiz_pct": round(b["quiz_sum"] / b["quiz_n"], 1) if b["quiz_n"] else None,
            "has_data": bool(b["enrollments"] or b["courses"] or prof_students),
        })

    # Teacher-wise engagement across ALL managed courses (owned + permitted)
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT permission.teacher_id, COUNT(DISTINCT permission.course_id)
            FROM teacher_course_permissions permission
            GROUP BY permission.teacher_id
        """)
        granted = {r[0]: r[1] for r in cur.fetchall()}
        cur.execute("""
            SELECT teacher_id, COUNT(*) FROM courses
            WHERE teacher_id IS NOT NULL GROUP BY teacher_id
        """)
        owned = {r[0]: r[1] for r in cur.fetchall()}
    finally:
        conn.close()

    teacher_names = {}
    conn = get_connection()
    try:
        for tid, name in conn.execute("SELECT id, name FROM teachers"):
            teacher_names[tid] = name
    finally:
        conn.close()

    teachers_out = []
    all_tids = set(teacher_names) | set(owned) | set(granted)
    for tid in sorted(all_tids):
        tid_courses = [r for r in course_rows if r[5] == tid]
        cids = {r[0] for r in tid_courses}
        # include permission-granted course ids
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT course_id FROM teacher_course_permissions WHERE teacher_id = ?
            """, (tid,))
            cids |= {r[0] for r in cur.fetchall()}
        finally:
            conn.close()
        teachers_out.append({
            "teacher_name": teacher_names.get(tid, f"Teacher #{tid}"),
            "owned_courses": owned.get(tid, 0),
            "permitted_courses": granted.get(tid, 0),
            "managed_courses": len(cids),
            "enrollments": sum(1 for c, _s in enroll_rows if c in cids),
            "submissions": sum(sub_stats.get(c, 0) for c in cids),
        })
    teachers_out.sort(key=lambda t: (-t["enrollments"], t["teacher_name"]))

    return {"programs": out, "teachers": teachers_out}


# -------------------------------------------------------------
# PHASE 5: AI ASSIGNMENT EVALUATION (additive)
# -------------------------------------------------------------

_EVAL_SPEC_FIELDS = (
    "problem_statement", "detailed_instructions", "requirements",
    "input_dataset", "expected_output", "programming_language",
)


def _normalize_rubric_items(rubric_items) -> list[dict]:
    """Validate and canonicalize rubric items for storage/fingerprinting."""
    if not isinstance(rubric_items, list):
        raise ValueError("Rubric must be a list of criteria.")
    if len(rubric_items) > 25:
        raise ValueError("A rubric can have at most 25 criteria.")
    clean = []
    seen = set()
    for item in rubric_items:
        if not isinstance(item, dict):
            raise ValueError("Each rubric criterion must be an object.")
        criterion = str(item.get("criterion") or "").strip()
        if not criterion:
            raise ValueError("Every rubric criterion needs a name.")
        kind = item.get("kind") or "descriptive"
        if kind not in ("objective", "descriptive", "coding"):
            raise ValueError("Criterion kind must be objective, descriptive or coding.")
        marks = item.get("max_marks")
        if type(marks) is not int or marks < 1 or marks > 100:
            raise ValueError("Criterion marks must be a whole number between 1 and 100.")
        key = criterion.lower()
        if key in seen:
            raise ValueError(f"Duplicate rubric criterion: {criterion}")
        seen.add(key)
        entry = {"criterion": criterion, "kind": kind, "max_marks": marks}
        expected = item.get("expected")
        if kind == "objective":
            if not isinstance(expected, dict):
                raise ValueError(
                    f"Objective criterion '{criterion}' needs an 'expected' spec."
                )
            accepted = expected.get("accepted")
            if not isinstance(accepted, list) or not accepted:
                raise ValueError(
                    f"Objective criterion '{criterion}' needs at least one accepted answer."
                )
            match = expected.get("match") or "normalized"
            if match not in ("exact", "normalized", "numeric"):
                raise ValueError("Objective match mode must be exact, normalized or numeric.")
            tolerance = expected.get("tolerance")
            if tolerance is not None and (
                not isinstance(tolerance, (int, float)) or tolerance < 0
            ):
                raise ValueError("Numeric tolerance must be a non-negative number.")
            entry["expected"] = {
                "accepted": [str(a) for a in accepted[:20]],
                "match": match,
                "tolerance": float(tolerance) if tolerance is not None else 0.0,
            }
        elif expected:
            entry["expected"] = str(expected)[:2000]
        clean.append(entry)
    clean.sort(key=lambda e: e["criterion"].lower())
    return clean


def _rubric_json_for_assignment(cursor, assignment_id: int):
    cursor.execute(
        "SELECT rubric_json FROM assignment_rubrics WHERE assignment_id = ?",
        (assignment_id,),
    )
    row = cursor.fetchone()
    return row[0] if row else None


def _eval_fingerprint(cursor, submission_id: int):
    """Fingerprint of every input an evaluation depends on (inside txn)."""
    cursor.execute("""
        SELECT s.submission_text, s.assignment_id,
               a.problem_statement, a.detailed_instructions, a.requirements,
               a.input_dataset, a.expected_output, a.programming_language,
               a.max_marks, a.max_xp
        FROM submissions s JOIN assignments a ON a.id = s.assignment_id
        WHERE s.id = ?
    """, (submission_id,))
    row = cursor.fetchone()
    if not row:
        return None
    rubric_raw = _rubric_json_for_assignment(cursor, row[1])
    try:
        rubric = json.loads(rubric_raw) if rubric_raw else None
    except ValueError:
        rubric = None
    payload = {
        "submission_text": row[0],
        "spec": {f: row[i] for i, f in enumerate(_EVAL_SPEC_FIELDS, start=2)},
        "rubric": rubric,
        "max_marks": row[8],
        "max_xp": row[9],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _assert_teacher_can_grade_assignment(cursor, teacher_id: int, assignment_id: int):
    """Resolve assignment -> course and enforce teacher-course permission."""
    cursor.execute("""
        SELECT a.course_id, c.course_type, c.program_code
        FROM assignments a JOIN courses c ON c.id = a.course_id
        WHERE a.id = ?
    """, (assignment_id,))
    row = cursor.fetchone()
    if not row:
        raise PermissionError("The teacher cannot review this assignment.")
    _assert_teacher_can_manage_course(cursor, teacher_id, row[2], row[0])


def upsert_assignment_rubric(assignment_id: int, teacher_id: int, rubric_items):
    """Create or replace the evaluation rubric for an assignment."""
    clean = _normalize_rubric_items(rubric_items)
    if not clean:
        raise ValueError("A rubric needs at least one criterion.")
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_can_grade_assignment(cursor, teacher_id, assignment_id)
        cursor.execute("""
            INSERT INTO assignment_rubrics (assignment_id, rubric_json, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(assignment_id) DO UPDATE SET
                rubric_json = excluded.rubric_json,
                updated_at = CURRENT_TIMESTAMP
        """, (assignment_id, json.dumps(clean, ensure_ascii=False)))
        conn.commit()
        return clean
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_assignment_rubric(assignment_id: int, teacher_id: int):
    """Return the rubric for an assignment the teacher may manage."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _assert_teacher_can_grade_assignment(cursor, teacher_id, assignment_id)
        raw = _rubric_json_for_assignment(cursor, assignment_id)
        if not raw:
            return []
        try:
            return json.loads(raw)
        except ValueError:
            return []
    finally:
        conn.close()


def create_auto_evaluation(
    teacher_id: int,
    submission_id: int,
    eval_type: str,
    suggested_marks,
    max_marks,
    confidence: str | None,
    reasoning: str,
    breakdown,
    model: str = "",
):
    """Store a pending AI evaluation. Never touches submissions."""
    if eval_type not in ("rubric_ai", "coding_static"):
        raise ValueError("Invalid evaluation type.")
    if suggested_marks is not None and (
        not isinstance(suggested_marks, (int, float)) or suggested_marks < 0
    ):
        raise ValueError("Suggested marks must be a non-negative number.")
    if confidence is not None and confidence not in ("high", "medium", "low"):
        raise ValueError("Confidence must be high, medium or low.")
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT assignment_id FROM submissions WHERE id = ?
        """, (submission_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The submission does not exist.")
        assignment_id = row[0]
        _assert_teacher_can_grade_assignment(cursor, teacher_id, assignment_id)
        fingerprint = _eval_fingerprint(cursor, submission_id)
        # Supersede older pending evaluations for this submission so only
        # the latest valid pending evaluation can be approved. History is
        # preserved — approved/rejected rows are never touched.
        cursor.execute("""
            UPDATE auto_evaluations SET status = 'stale'
            WHERE submission_id = ? AND status = 'pending'
        """, (submission_id,))
        cursor.execute("""
            INSERT INTO auto_evaluations (
                submission_id, assignment_id, teacher_id, eval_type,
                suggested_marks, suggested_xp, max_marks, confidence,
                reasoning, breakdown_json, input_fingerprint, status, model
            ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, 'pending', ?)
        """, (
            submission_id, assignment_id, teacher_id, eval_type,
            suggested_marks, max_marks, confidence,
            (reasoning or "").strip(),
            json.dumps(breakdown, ensure_ascii=False) if breakdown is not None else None,
            fingerprint, (model or "")[:80],
        ))
        eval_id = cursor.lastrowid
        conn.commit()
        return eval_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_EVAL_SELECT = """
    SELECT e.id, e.submission_id, e.assignment_id, e.teacher_id, e.eval_type,
           e.suggested_marks, e.suggested_xp, e.max_marks, e.confidence,
           e.breakdown_json, e.reasoning, e.input_fingerprint, e.status,
           e.model, e.created_at, e.reviewed_at, e.approved_xp,
           e.approved_feedback, s.name, s.id
    FROM auto_evaluations e
    JOIN submissions sub ON sub.id = e.submission_id
    JOIN students s ON s.id = sub.student_id
"""


def _eval_row_dict(r):
    try:
        breakdown = json.loads(r[9]) if r[9] else None
    except ValueError:
        breakdown = None
    return {
        "id": r[0], "submission_id": r[1], "assignment_id": r[2],
        "teacher_id": r[3], "eval_type": r[4],
        "suggested_marks": r[5], "suggested_xp": r[6], "max_marks": r[7],
        "confidence": r[8], "reasoning": r[10], "breakdown": breakdown,
        "input_fingerprint": r[11], "status": r[12], "model": r[13],
        "created_at": r[14], "reviewed_at": r[15],
        "approved_xp": r[16], "approved_feedback": r[17],
        "student_name": r[18], "student_id": r[19],
    }


def get_auto_evaluations_for_assignment(assignment_id: int, teacher_id: int):
    """All AI evaluations for an assignment + live staleness flags (read-only)."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _assert_teacher_can_grade_assignment(cursor, teacher_id, assignment_id)
        cursor.execute(_EVAL_SELECT + """
            WHERE e.assignment_id = ?
            ORDER BY e.id DESC
        """, (assignment_id,))
        rows = cursor.fetchall()
        # Staleness is computed, never written during reads.
        sub_ids = [r[1] for r in rows]
        fps = {}
        for sid in set(sub_ids):
            fps[sid] = _eval_fingerprint(cursor, sid)
        result = []
        for r in rows:
            d = _eval_row_dict(r)
            current = fps.get(r[1])
            d["is_stale"] = (
                r[12] == "pending" and current is not None
                and current != r[11]
            )
            result.append(d)
        return result
    finally:
        conn.close()


def sync_auto_evaluation_staleness(assignment_id: int, teacher_id: int) -> int:
    """Controlled write: mark pending evals 'stale' when inputs changed."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_teacher_can_grade_assignment(cursor, teacher_id, assignment_id)
        cursor.execute("""
            SELECT id, submission_id, input_fingerprint
            FROM auto_evaluations
            WHERE assignment_id = ? AND status = 'pending'
        """, (assignment_id,))
        rows = cursor.fetchall()
        stale_ids = []
        for eval_id, sid, fp in rows:
            if _eval_fingerprint(cursor, sid) != fp:
                stale_ids.append(eval_id)
        for eval_id in stale_ids:
            cursor.execute("""
                UPDATE auto_evaluations SET status = 'stale'
                WHERE id = ? AND status = 'pending'
            """, (eval_id,))
        conn.commit()
        return len(stale_ids)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def approve_auto_evaluation(
    eval_id: int,
    teacher_id: int,
    score_xp: int,
    feedback: str,
):
    """Atomically approve an AI evaluation and apply the grade.

    Mirrors grade_student_submission exactly: same permission check,
    max_xp validation, XP-delta logic, and submissions update — plus the
    auto_evaluations status transition, all in ONE transaction.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT e.submission_id, e.assignment_id, e.status,
                   e.input_fingerprint, sub.student_id, sub.score_xp
            FROM auto_evaluations e
            JOIN submissions sub ON sub.id = e.submission_id
            WHERE e.id = ?
        """, (eval_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The evaluation does not exist.")
        submission_id, assignment_id, status, fp, student_id, prev_xp = row
        if status != "pending":
            raise ValueError(
                f"This evaluation was already {status}; it cannot be approved again."
            )
        _assert_teacher_can_grade_assignment(cursor, teacher_id, assignment_id)

        # Race-safe staleness check inside the approval transaction.
        current_fp = _eval_fingerprint(cursor, submission_id)
        if current_fp != fp:
            cursor.execute("""
                UPDATE auto_evaluations SET status = 'stale'
                WHERE id = ? AND status = 'pending'
            """, (eval_id,))
            conn.commit()
            raise ValueError(
                "The submission, assignment or rubric changed since this "
                "evaluation was generated. It was marked stale — regenerate it."
            )

        # --- identical grading rules to grade_student_submission ---
        if type(score_xp) is not int or score_xp < 0:
            raise ValueError("The awarded XP must be a non-negative whole number.")
        cursor.execute(
            "SELECT max_xp FROM assignments WHERE id = ?", (assignment_id,)
        )
        max_xp = cursor.fetchone()[0]
        if score_xp > max_xp:
            raise ValueError("The awarded XP cannot exceed the assignment maximum.")
        additional_xp = max(0, score_xp - prev_xp)
        cursor.execute("""
            UPDATE submissions
            SET submission_status = 'Graded', score_xp = ?, teacher_feedback = ?,
                graded_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (score_xp, (feedback or "").strip(), submission_id))
        if additional_xp > 0:
            cursor.execute(
                "UPDATE students SET xp_points = xp_points + ? WHERE id = ?",
                (additional_xp, student_id),
            )
        cursor.execute("""
            UPDATE auto_evaluations
            SET status = 'approved', reviewed_at = CURRENT_TIMESTAMP,
                approved_xp = ?, approved_feedback = ?
            WHERE id = ? AND status = 'pending'
        """, (score_xp, (feedback or "").strip(), eval_id))
        cursor.execute(
            "SELECT title FROM assignments WHERE id = ?", (assignment_id,))
        title_row = cursor.fetchone()
        assignment_title = title_row[0] if title_row else "Assignment"
        cursor.execute(
            "SELECT name FROM students WHERE id = ?", (student_id,))
        _sn = cursor.fetchone()
        student_name = _sn[0] if _sn else ""
        cursor.execute(
            "SELECT name FROM teachers WHERE id = ?", (teacher_id,))
        _tn = cursor.fetchone()
        teacher_name = _tn[0] if _tn else ""
        fb = (feedback or "").strip()
        graded_title = f"Assignment graded: {assignment_title}"
        graded_message = (
            f"Your submission scored {score_xp}/{max_xp} XP."
            + (f" Feedback: {fb[:300]}" if fb else ""))
        notify = not _grading_notification_exists(
            cursor, student_id, submission_id)
        if notify:
            _insert_notification(
                cursor, student_id, "assignment_graded",
                graded_title, graded_message,
                related_assignment_id=assignment_id,
                related_submission_id=submission_id)
            _fanout_parent_notifications(
                cursor, student_id, "assignment_graded",
                graded_title, graded_message,
                related_assignment_id=assignment_id)
            _insert_admin_notification(
                cursor, "assignment_graded", graded_title,
                f"{student_name}'s submission for \"{assignment_title}\" "
                f"was graded: {score_xp}/{max_xp} XP.",
                actor_type="teacher", actor_name=teacher_name,
                related_student_id=student_id,
                related_assignment_id=assignment_id,
                related_submission_id=submission_id)
        conn.commit()
        if notify:
            try:
                from utils.notification_dispatch import notify_parents_post_commit
                notify_parents_post_commit(
                    student_id, "assignment_graded", graded_title, graded_message)
            except Exception:
                pass
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_assignment_eval_context(assignment_id: int, teacher_id: int):
    """Assignment spec fields needed for AI evaluation (permission-checked)."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _assert_teacher_can_grade_assignment(cursor, teacher_id, assignment_id)
        cursor.execute("""
            SELECT a.id, a.title, a.problem_statement, a.detailed_instructions,
                   a.requirements, a.input_dataset, a.expected_output,
                   a.programming_language, a.max_marks, a.max_xp
            FROM assignments a WHERE a.id = ?
        """, (assignment_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The assignment does not exist.")
        return {
            "id": row[0], "title": row[1], "problem_statement": row[2],
            "detailed_instructions": row[3], "requirements": row[4],
            "input_dataset": row[5], "expected_output": row[6],
            "programming_language": row[7], "max_marks": row[8],
            "max_xp": row[9],
        }
    finally:
        conn.close()


def reject_auto_evaluation(eval_id: int, teacher_id: int):
    """Mark a pending evaluation rejected. Does not touch submissions."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            SELECT e.assignment_id, e.status
            FROM auto_evaluations e WHERE e.id = ?
        """, (eval_id,))
        row = cursor.fetchone()
        if not row:
            raise PermissionError("The evaluation does not exist.")
        _assert_teacher_can_grade_assignment(cursor, teacher_id, row[0])
        if row[1] != "pending":
            raise ValueError(f"This evaluation is already {row[1]}.")
        cursor.execute("""
            UPDATE auto_evaluations
            SET status = 'rejected', reviewed_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'pending'
        """, (eval_id,))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# STUDENT NOTIFICATIONS
# -------------------------------------------------------------

def _insert_notification(
    cursor,
    student_id: int,
    notification_type: str,
    title: str,
    message: str = "",
    related_assignment_id: int | None = None,
    related_question_paper_id: int | None = None,
    related_submission_id: int | None = None,
) -> None:
    """Insert one notification using an existing transaction cursor."""
    cursor.execute("""
        INSERT INTO notifications (
            student_id, notification_type, title, message,
            related_assignment_id, related_question_paper_id,
            related_submission_id, is_read
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
    """, (
        student_id, notification_type, (title or "").strip()[:200],
        (message or "").strip()[:1000],
        related_assignment_id, related_question_paper_id,
        related_submission_id,
    ))


def record_email_delivery(
    recipient: str,
    subject: str,
    email_kind: str,
    status: str,
    attempts: int = 1,
    detail: str = "",
) -> None:
    """Persist one email delivery outcome for observability.

    status is one of: provider_accepted, failed, suppressed, not_configured.
    created_at records when the final outcome was persisted. Provider
    acceptance does not confirm delivery to the recipient's inbox.
    Never raises — logging must not break the caller's flow.
    """
    try:
        create_tables()
        conn = get_connection()
        try:
            conn.execute("""
                INSERT INTO email_delivery_log
                    (recipient, subject, email_kind, status, attempts, detail)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                (recipient or "")[:200], (subject or "")[:200],
                (email_kind or "")[:60], (status or "")[:20],
                int(attempts or 1), (detail or "")[:500],
            ))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        logger.exception(
            "Could not persist email delivery outcome (kind=%s, status=%s)",
            email_kind,
            status,
        )


def _grading_notification_exists(
    cursor, student_id: int, submission_id: int | None
) -> bool:
    """True if this submission already produced a grading notification."""
    if submission_id is None:
        return False
    cursor.execute("""
        SELECT 1 FROM notifications
        WHERE student_id = ? AND notification_type = 'assignment_graded'
          AND related_submission_id = ?
        LIMIT 1
    """, (student_id, submission_id))
    return cursor.fetchone() is not None


def create_notification(
    student_id: int,
    notification_type: str,
    title: str,
    message: str = "",
    related_assignment_id: int | None = None,
    related_question_paper_id: int | None = None,
) -> int:
    """Create a standalone notification for a student (own transaction)."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM students WHERE id = ?", (student_id,))
        if not cursor.fetchone():
            raise PermissionError("The student does not exist.")
        _insert_notification(
            cursor, student_id, notification_type, title, message,
            related_assignment_id, related_question_paper_id)
        conn.commit()
        return cursor.lastrowid
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_student_notifications(student_id: int, limit: int = 50) -> list[dict]:
    """Return a student's notifications, newest first."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, student_id, notification_type, title, message,
               related_assignment_id, related_question_paper_id,
               is_read, created_at
        FROM notifications
        WHERE student_id = ?
        ORDER BY id DESC
        LIMIT ?
    """, (student_id, int(limit)))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "student_id": r[1], "type": r[2], "title": r[3],
        "message": r[4], "assignment_id": r[5], "paper_id": r[6],
        "is_read": bool(r[7]), "created_at": r[8],
    } for r in rows]


def get_unread_notification_count(student_id: int) -> int:
    """Count unread notifications for a student."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT COUNT(*) FROM notifications
        WHERE student_id = ? AND is_read = 0
    """, (student_id,))
    count = cursor.fetchone()[0]
    conn.close()
    return count


def mark_notification_read(notification_id: int, student_id: int) -> bool:
    """Mark one notification read — scoped to the owning student."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE notifications SET is_read = 1
            WHERE id = ? AND student_id = ?
        """, (notification_id, student_id))
        changed = cursor.rowcount > 0
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_all_notifications_read(student_id: int) -> int:
    """Mark all of a student's notifications read. Returns rows updated."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE notifications SET is_read = 1
            WHERE student_id = ? AND is_read = 0
        """, (student_id,))
        changed = cursor.rowcount
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# TEACHER NOTIFICATIONS
# -------------------------------------------------------------

def _insert_teacher_notification(
    cursor,
    teacher_id: int,
    notification_type: str,
    title: str,
    message: str = "",
    related_assignment_id: int | None = None,
    related_submission_id: int | None = None,
    related_paper_id: int | None = None,
    related_paper_submission_id: int | None = None,
) -> None:
    """Insert one teacher notification using an existing transaction cursor."""
    cursor.execute("SELECT 1 FROM teachers WHERE id = ?", (teacher_id,))
    if not cursor.fetchone():
        return
    cursor.execute("""
        INSERT INTO teacher_notifications (
            teacher_id, notification_type, title, message,
            related_assignment_id, related_submission_id,
            related_paper_id, related_paper_submission_id, is_read
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
    """, (
        teacher_id, notification_type, (title or "").strip()[:200],
        (message or "").strip()[:1000],
        related_assignment_id, related_submission_id,
        related_paper_id, related_paper_submission_id,
    ))


def get_teacher_notifications(teacher_id: int, limit: int = 50) -> list[dict]:
    """Return a teacher's notifications, newest first (teacher-scoped)."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, teacher_id, notification_type, title, message,
               related_assignment_id, related_submission_id,
               related_paper_id, related_paper_submission_id,
               is_read, created_at
        FROM teacher_notifications
        WHERE teacher_id = ?
        ORDER BY id DESC
        LIMIT ?
    """, (teacher_id, int(limit)))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "teacher_id": r[1], "type": r[2], "title": r[3],
        "message": r[4], "assignment_id": r[5], "submission_id": r[6],
        "paper_id": r[7], "paper_submission_id": r[8],
        "is_read": bool(r[9]), "created_at": r[10],
    } for r in rows]


def get_unread_teacher_notification_count(teacher_id: int) -> int:
    """Count unread notifications for a teacher."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT COUNT(*) FROM teacher_notifications
        WHERE teacher_id = ? AND is_read = 0
    """, (teacher_id,))
    count = cursor.fetchone()[0]
    conn.close()
    return count


def mark_teacher_notification_read(notification_id: int, teacher_id: int) -> bool:
    """Mark one teacher notification read — scoped to the owning teacher."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE teacher_notifications SET is_read = 1
            WHERE id = ? AND teacher_id = ?
        """, (notification_id, teacher_id))
        changed = cursor.rowcount > 0
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_all_teacher_notifications_read(teacher_id: int) -> int:
    """Mark all of a teacher's notifications read. Returns rows updated."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE teacher_notifications SET is_read = 1
            WHERE teacher_id = ? AND is_read = 0
        """, (teacher_id,))
        changed = cursor.rowcount
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# PARENT NOTIFICATIONS
# -------------------------------------------------------------

def _insert_parent_notification(
    cursor,
    parent_id: int,
    student_id: int,
    notification_type: str,
    title: str,
    message: str = "",
    related_assignment_id: int | None = None,
    related_question_paper_id: int | None = None,
) -> None:
    """Insert one parent notification, only if the parent is linked to the student."""
    cursor.execute(
        "SELECT 1 FROM parents WHERE id = ? AND student_id = ?",
        (parent_id, student_id))
    if not cursor.fetchone():
        return
    cursor.execute("""
        INSERT INTO parent_notifications (
            parent_id, student_id, notification_type, title, message,
            related_assignment_id, related_question_paper_id, is_read
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0)
    """, (
        parent_id, student_id, notification_type,
        (title or "").strip()[:200], (message or "").strip()[:1000],
        related_assignment_id, related_question_paper_id,
    ))


def _fanout_parent_notifications(
    cursor,
    student_id: int,
    notification_type: str,
    title: str,
    message: str = "",
    related_assignment_id: int | None = None,
    related_question_paper_id: int | None = None,
) -> int:
    """Insert a notification for every guardian linked to the student.

    Uses the caller's transaction cursor so the fan-out commits atomically
    with the event that triggered it. Returns the number of rows inserted.
    """
    cursor.execute(
        "SELECT id FROM parents WHERE student_id = ? ORDER BY id",
        (student_id,))
    parent_ids = [row[0] for row in cursor.fetchall()]
    for parent_id in parent_ids:
        _insert_parent_notification(
            cursor, parent_id, student_id, notification_type, title, message,
            related_assignment_id, related_question_paper_id)
    return len(parent_ids)


def get_parent_notifications(parent_id: int, limit: int = 50) -> list[dict]:
    """Return a guardian's notifications for their linked student, newest first."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT pn.id, pn.parent_id, pn.student_id, pn.notification_type,
               pn.title, pn.message, pn.related_assignment_id,
               pn.related_question_paper_id, pn.is_read, pn.created_at,
               s.name AS student_name
        FROM parent_notifications pn
        LEFT JOIN students s ON s.id = pn.student_id
        WHERE pn.parent_id = ?
        ORDER BY pn.id DESC
        LIMIT ?
    """, (parent_id, int(limit)))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "parent_id": r[1], "student_id": r[2], "type": r[3],
        "title": r[4], "message": r[5], "assignment_id": r[6],
        "paper_id": r[7], "is_read": bool(r[8]), "created_at": r[9],
        "student_name": r[10] or "",
    } for r in rows]


def get_unread_parent_notification_count(parent_id: int) -> int:
    """Count unread notifications for a guardian."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT COUNT(*) FROM parent_notifications
        WHERE parent_id = ? AND is_read = 0
    """, (parent_id,))
    count = cursor.fetchone()[0]
    conn.close()
    return count


def mark_parent_notification_read(notification_id: int, parent_id: int) -> bool:
    """Mark one parent notification read — scoped to the owning guardian."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE parent_notifications SET is_read = 1
            WHERE id = ? AND parent_id = ?
        """, (notification_id, parent_id))
        changed = cursor.rowcount > 0
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_all_parent_notifications_read(parent_id: int) -> int:
    """Mark all of a guardian's notifications read. Returns rows updated."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE parent_notifications SET is_read = 1
            WHERE parent_id = ? AND is_read = 0
        """, (parent_id,))
        changed = cursor.rowcount
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# ADMIN ACTIVITY NOTIFICATIONS
# -------------------------------------------------------------

def _insert_admin_notification(
    cursor,
    notification_type: str,
    title: str,
    message: str = "",
    actor_type: str = "",
    actor_name: str = "",
    related_student_id: int | None = None,
    related_teacher_id: int | None = None,
    related_parent_id: int | None = None,
    related_assignment_id: int | None = None,
    related_question_paper_id: int | None = None,
    related_submission_id: int | None = None,
) -> None:
    """Insert one platform-wide admin activity entry using the caller's cursor."""
    cursor.execute("""
        INSERT INTO admin_notifications (
            notification_type, title, message, actor_type, actor_name,
            related_student_id, related_teacher_id, related_parent_id,
            related_assignment_id, related_question_paper_id,
            related_submission_id, is_read
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
    """, (
        notification_type, (title or "").strip()[:200],
        (message or "").strip()[:1000],
        (actor_type or "").strip()[:40], (actor_name or "").strip()[:120],
        related_student_id, related_teacher_id, related_parent_id,
        related_assignment_id, related_question_paper_id,
        related_submission_id,
    ))


def record_admin_activity(
    notification_type: str,
    title: str,
    message: str = "",
    actor_type: str = "",
    actor_name: str = "",
    related_student_id: int | None = None,
    related_teacher_id: int | None = None,
    related_parent_id: int | None = None,
    related_assignment_id: int | None = None,
    related_question_paper_id: int | None = None,
    related_submission_id: int | None = None,
) -> int:
    """Record a platform activity event for the admin feed (own transaction)."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _insert_admin_notification(
            cursor, notification_type, title, message, actor_type, actor_name,
            related_student_id, related_teacher_id, related_parent_id,
            related_assignment_id, related_question_paper_id,
            related_submission_id)
        conn.commit()
        return cursor.lastrowid
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_admin_notifications(limit: int = 100) -> list[dict]:
    """Return admin activity entries, newest first."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, notification_type, title, message, actor_type, actor_name,
               related_student_id, related_teacher_id, related_parent_id,
               related_assignment_id, related_question_paper_id,
               related_submission_id, is_read, created_at
        FROM admin_notifications
        ORDER BY id DESC
        LIMIT ?
    """, (int(limit),))
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r[0], "type": r[1], "title": r[2], "message": r[3],
        "actor_type": r[4], "actor_name": r[5],
        "student_id": r[6], "teacher_id": r[7], "parent_id": r[8],
        "assignment_id": r[9], "paper_id": r[10], "submission_id": r[11],
        "is_read": bool(r[12]), "created_at": r[13],
    } for r in rows]


def get_unread_admin_notification_count() -> int:
    """Count unread admin activity entries."""
    create_tables()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COUNT(*) FROM admin_notifications WHERE is_read = 0")
    count = cursor.fetchone()[0]
    conn.close()
    return count


def mark_admin_notification_read(notification_id: int) -> bool:
    """Mark one admin activity entry read."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE admin_notifications SET is_read = 1 WHERE id = ?",
            (notification_id,))
        changed = cursor.rowcount > 0
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_all_admin_notifications_read() -> int:
    """Mark all admin activity entries read. Returns rows updated."""
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE admin_notifications SET is_read = 1 WHERE is_read = 0")
        changed = cursor.rowcount
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def dispatch_student_learning_event(
    student_id: int,
    notification_type: str,
    title: str,
    message: str = "",
    related_assignment_id: int | None = None,
    related_question_paper_id: int | None = None,
    actor_type: str = "system",
    actor_name: str = "",
    send_email: bool = True,
    event_key: str | None = None,
) -> None:
    """Fan out one learning event to student + linked parents + admin feed.

    Notification rows commit in a single transaction; guardian emails are
    queued only afterwards and never affect the committed rows.
    """
    create_tables()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _insert_notification(
            cursor, student_id, notification_type, title, message,
            related_assignment_id=related_assignment_id,
            related_question_paper_id=related_question_paper_id)
        _fanout_parent_notifications(
            cursor, student_id, notification_type, title, message,
            related_assignment_id=related_assignment_id,
            related_question_paper_id=related_question_paper_id)
        _insert_admin_notification(
            cursor, notification_type, title, message,
            actor_type=actor_type, actor_name=actor_name,
            related_student_id=student_id,
            related_assignment_id=related_assignment_id,
            related_question_paper_id=related_question_paper_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if send_email:
        try:
            from utils.notification_dispatch import queue_parent_event_emails
            queue_parent_event_emails(
                student_id, notification_type, title, message, event_key)
        except Exception:
            logging.getLogger(__name__).exception(
                "Could not queue post-commit parent email (type=%s)",
                notification_type,
            )


# ---------------------------------------------------------------------------
# Admin Portal — User Management & Safe Account Deletion
# ---------------------------------------------------------------------------

_PROTECTED_TEACHER_EMAILS = {"admin@learnai.com"}


def get_admin_parents(admin_session: dict) -> list[dict]:
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        cursor = conn.execute("""
            SELECT p.id, p.student_id, p.parent_name, p.parent_email,
                   p.phone, p.created_at, s.name AS student_name
            FROM parents p
            LEFT JOIN students s ON s.id = p.student_id
            ORDER BY p.parent_name COLLATE NOCASE, p.id
        """)
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    finally:
        conn.close()


def _student_link_counts(cursor, student_id: int) -> dict:
    def count(table: str) -> int:
        return cursor.execute(
            f"SELECT COUNT(*) FROM {table} WHERE student_id = ?", (student_id,)
        ).fetchone()[0]

    return {
        "Enrollments": count("enrollments"),
        "Submissions": count("submissions"),
        "Assignment targets": count("assignment_targets"),
        "Paper submissions": count("paper_submissions"),
        "Quiz progress": count("quiz_progress"),
        "Topic quiz attempts": count("topic_quiz_attempts"),
        "Topic progress": count("topic_progress"),
        "Assessments": count("assessments"),
        "Recommendations": count("recommendations"),
        "Chat history": count("chat_history"),
        "Badges": count("student_badges"),
        "Certificates": count("certificates"),
        "Notifications": count("notifications"),
        "Academic profiles": count("student_academic_profiles"),
        "Parent notes": count("parent_notes"),
        "Linked parents": count("parents"),
    }


def _teacher_link_counts(cursor, teacher_id: int) -> dict:
    def count(table: str) -> int:
        return cursor.execute(
            f"SELECT COUNT(*) FROM {table} WHERE teacher_id = ?", (teacher_id,)
        ).fetchone()[0]

    courses_owned = count("courses")
    assignments_owned = count("assignments")
    papers_owned = count("question_papers")
    exam_papers_owned = count("exam_papers")
    # Historical audit references: these columns record WHO approved or
    # authorized a past academic action. They must never be reassigned or
    # deleted, so any row blocks teacher deletion outright.
    audit_exam_approvals = cursor.execute(
        "SELECT COUNT(*) FROM exam_submissions WHERE approved_by = ?",
        (teacher_id,),
    ).fetchone()[0]
    audit_retake_authorizations = cursor.execute(
        "SELECT COUNT(*) FROM exam_retake_authorizations WHERE authorized_by = ?",
        (teacher_id,),
    ).fetchone()[0]
    audit_certificate_approvals = cursor.execute(
        "SELECT COUNT(*) FROM certificate_approvals WHERE approved_by_teacher_id = ?",
        (teacher_id,),
    ).fetchone()[0]
    audit_total = (
        audit_exam_approvals + audit_retake_authorizations
        + audit_certificate_approvals
    )
    return {
        "Assigned courses": courses_owned,
        "Course permissions": cursor.execute(
            "SELECT COUNT(*) FROM teacher_course_permissions WHERE teacher_id = ?",
            (teacher_id,),
        ).fetchone()[0],
        "Program permissions": cursor.execute(
            "SELECT COUNT(*) FROM teacher_program_permissions WHERE teacher_id = ?",
            (teacher_id,),
        ).fetchone()[0],
        "Assignments created": assignments_owned,
        "Question papers created": papers_owned,
        "Final Exam papers created": exam_papers_owned,
        "Auto-evaluation records": count("auto_evaluations"),
        "Teacher notifications": count("teacher_notifications"),
        "Exam results approved (audit)": audit_exam_approvals,
        "Retake authorizations issued (audit)": audit_retake_authorizations,
        "Certificate approvals issued (audit)": audit_certificate_approvals,
        "_blocking": courses_owned + assignments_owned + papers_owned + exam_papers_owned,
        "_audit_blocking": audit_total,
    }


def get_admin_user_link_counts(admin_session: dict, user_type: str, user_id: int) -> dict:
    """Return per-category linked-record counts for a deletion preview."""
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        cursor = conn.cursor()
        if user_type == "student":
            exists = cursor.execute(
                "SELECT 1 FROM students WHERE id = ?", (user_id,)
            ).fetchone()
            if not exists:
                raise LookupError("Student account not found.")
            counts = _student_link_counts(cursor, user_id)
        elif user_type == "teacher":
            exists = cursor.execute(
                "SELECT 1 FROM teachers WHERE id = ?", (user_id,)
            ).fetchone()
            if not exists:
                raise LookupError("Teacher account not found.")
            counts = _teacher_link_counts(cursor, user_id)
        elif user_type == "parent":
            exists = cursor.execute(
                "SELECT 1 FROM parents WHERE id = ?", (user_id,)
            ).fetchone()
            if not exists:
                raise LookupError("Parent account not found.")
            counts = {
                "Linked students": cursor.execute(
                    "SELECT COUNT(*) FROM parents WHERE id = ? AND student_id IS NOT NULL",
                    (user_id,),
                ).fetchone()[0],
                "Parent notes (shared table)": cursor.execute(
                    "SELECT COUNT(*) FROM parent_notes pn "
                    "JOIN parents p ON p.student_id = pn.student_id "
                    "WHERE p.id = ?",
                    (user_id,),
                ).fetchone()[0],
            }
        else:
            raise ValueError("Unknown account type.")
        return counts
    finally:
        conn.close()


def delete_admin_student(admin_session: dict, student_id: int) -> None:
    """Permanently delete a student and all dependent rows in one transaction."""
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if not cursor.execute(
            "SELECT 1 FROM students WHERE id = ?", (student_id,)
        ).fetchone():
            raise LookupError("Student account not found.")

        submission_ids = [
            row[0] for row in cursor.execute(
                "SELECT id FROM submissions WHERE student_id = ?", (student_id,)
            )
        ]
        if submission_ids:
            placeholders = ",".join("?" for _ in submission_ids)
            cursor.execute(
                f"DELETE FROM auto_evaluations WHERE submission_id IN ({placeholders})",
                submission_ids,
            )
        cursor.execute(
            "DELETE FROM paper_submission_answers WHERE submission_id IN "
            "(SELECT id FROM paper_submissions WHERE student_id = ?)",
            (student_id,),
        )
        cursor.execute(
            "DELETE FROM exam_submission_answers WHERE submission_id IN "
            "(SELECT id FROM exam_submissions WHERE student_id = ?)",
            (student_id,),
        )
        for table in (
            "exam_submissions", "paper_submissions", "notifications",
            "parent_notes", "chat_history", "recommendations", "assessments",
            "quiz_progress", "topic_quiz_attempts", "topic_progress",
            "student_badges", "certificates", "submissions",
            "assignment_targets", "enrollments", "student_academic_profiles",
            "parents",
        ):
            cursor.execute(
                f"DELETE FROM {table} WHERE student_id = ?", (student_id,)
            )
        cursor.execute("DELETE FROM students WHERE id = ?", (student_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_admin_parent(admin_session: dict, parent_id: int) -> None:
    """Permanently delete a parent account. Linked student data is preserved."""
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if not cursor.execute(
            "SELECT 1 FROM parents WHERE id = ?", (parent_id,)
        ).fetchone():
            raise LookupError("Parent account not found.")
        # Guardian notifications belong to the account being deleted;
        # removing them first keeps the parents FK satisfied.
        cursor.execute(
            "DELETE FROM parent_notifications WHERE parent_id = ?",
            (parent_id,))
        cursor.execute("DELETE FROM parents WHERE id = ?", (parent_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_admin_teacher(
    admin_session: dict,
    teacher_id: int,
    reassign_to_teacher_id: int | None = None,
) -> None:
    """Delete a teacher after ownership dependencies are resolved.

    Courses, assignments and question papers owned by the teacher must be
    reassigned to another teacher; otherwise deletion is blocked.
    """
    _require_admin_session(admin_session)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        teacher = cursor.execute(
            "SELECT id, email FROM teachers WHERE id = ?", (teacher_id,)
        ).fetchone()
        if not teacher:
            raise LookupError("Teacher account not found.")

        counts = _teacher_link_counts(cursor, teacher_id)
        if counts["_audit_blocking"]:
            raise PermissionError(
                "Teacher has historical audit records (approved exam "
                "results, retake authorizations or certificate approvals). "
                "These records must be preserved, so the teacher account "
                "cannot be deleted."
            )
        blocking = counts["_blocking"]
        if blocking:
            if reassign_to_teacher_id is None:
                raise PermissionError(
                    "Teacher owns courses, assignments or question papers. "
                    "Reassign ownership to another teacher before deleting."
                )
            if reassign_to_teacher_id == teacher_id:
                raise ValueError("Choose a different teacher for reassignment.")
            if not cursor.execute(
                "SELECT 1 FROM teachers WHERE id = ?", (reassign_to_teacher_id,)
            ).fetchone():
                raise LookupError("Reassignment target teacher not found.")
            cursor.execute(
                "UPDATE courses SET teacher_id = ? WHERE teacher_id = ?",
                (reassign_to_teacher_id, teacher_id),
            )
            cursor.execute(
                "UPDATE assignments SET teacher_id = ? WHERE teacher_id = ?",
                (reassign_to_teacher_id, teacher_id),
            )
            cursor.execute(
                "UPDATE question_papers SET teacher_id = ? WHERE teacher_id = ?",
                (reassign_to_teacher_id, teacher_id),
            )
            # auto_evaluations are grading records tied to submissions;
            # preserve them and re-point ownership to the new teacher.
            cursor.execute(
                "UPDATE auto_evaluations SET teacher_id = ? WHERE teacher_id = ?",
                (reassign_to_teacher_id, teacher_id),
            )
            # Final Exam papers follow the same ownership-transfer rule as
            # question papers so teacher deletion never violates the FK.
            cursor.execute(
                "UPDATE exam_papers SET teacher_id = ? WHERE teacher_id = ?",
                (reassign_to_teacher_id, teacher_id),
            )

        cursor.execute(
            "DELETE FROM teacher_notifications WHERE teacher_id = ?", (teacher_id,)
        )
        cursor.execute(
            "DELETE FROM teacher_course_permissions WHERE teacher_id = ?",
            (teacher_id,),
        )
        cursor.execute(
            "DELETE FROM teacher_program_permissions WHERE teacher_id = ?",
            (teacher_id,),
        )
        cursor.execute("DELETE FROM teachers WHERE id = ?", (teacher_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------
# EMAIL QUEUE (idempotent background delivery)
#
# The queue table is intentionally NOT created by create_tables(). It is an
# explicit, additive migration so application startup never changes the live
# database until the operator approves and runs create_email_queue_schema().
# -------------------------------------------------------------

def email_queue_available() -> bool:
    """Return True only when the approved email_queue migration exists."""
    conn = get_connection()
    try:
        return _table_exists(conn.cursor(), "email_queue")
    finally:
        conn.close()


def create_email_queue_schema() -> None:
    """Explicit additive migration for the background email queue.

    Call only on a disposable database or after the live-database approval
    gate. This is deliberately separate from create_tables().
    """
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS email_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                recipient TEXT NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                body_text TEXT NOT NULL DEFAULT '',
                email_kind TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued','sending','sent','failed','suppressed','not_configured')),
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3,
                next_attempt_at REAL NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                sent_at TIMESTAMP
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_email_queue_due "
            "ON email_queue(status, next_attempt_at, id)"
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _require_email_queue() -> None:
    if not email_queue_available():
        raise RuntimeError(
            "Email queue migration has not been applied. "
            "Run create_email_queue_schema() only after approval."
        )


def enqueue_email_message(
    event_id: str,
    recipient: str,
    subject: str,
    body_text: str,
    email_kind: str = "learning_event",
    max_attempts: int = 3,
) -> dict:
    """Queue one rendered email. ``event_id`` makes retries idempotent."""
    create_tables()
    _require_email_queue()
    event_id = str(event_id or "").strip()
    recipient = str(recipient or "").strip().lower()
    if not event_id or not recipient:
        raise ValueError("An email event id and recipient are required.")
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR IGNORE INTO email_queue
                (event_id, recipient, subject, body_text, email_kind, max_attempts)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (event_id, recipient, str(subject or ""), str(body_text or ""),
              str(email_kind or "learning_event"), int(max_attempts)))
        inserted = cursor.rowcount > 0
        row = cursor.execute(
            "SELECT id, status FROM email_queue WHERE event_id = ?",
            (event_id,)).fetchone()
        conn.commit()
        return {"queued": inserted, "id": row[0] if row else None,
                "status": row[1] if row else None}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def claim_due_email_messages(limit: int = 10, now: float | None = None) -> list[dict]:
    """Claim queued messages whose retry time has arrived."""
    create_tables()
    if not email_queue_available():
        return []
    now = time.time() if now is None else float(now)
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        rows = cursor.execute("""
            SELECT id, event_id, recipient, subject, body_text, email_kind, attempts, max_attempts
            FROM email_queue
            WHERE status = 'queued' AND next_attempt_at <= ?
            ORDER BY id
            LIMIT ?
        """, (now, int(limit))).fetchall()
        claimed = []
        for row in rows:
            cursor.execute("""
                UPDATE email_queue
                SET status = 'sending', attempts = attempts + 1,
                    updated_at = ?
                WHERE id = ? AND status = 'queued'
            """, (_utc_str(_utc_now()), row[0],))
            if cursor.rowcount:
                claimed.append({
                    "id": row[0], "event_id": row[1], "recipient": row[2],
                    "subject": row[3], "body_text": row[4], "email_kind": row[5],
                    "attempts": row[6] + 1, "max_attempts": row[7],
                })
        conn.commit()
        return claimed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def complete_email_message(queue_id: int, status: str, detail: str = "") -> None:
    """Mark a claimed message sent/failed/suppressed/not_configured."""
    create_tables()
    _require_email_queue()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            UPDATE email_queue
            SET status = ?, last_error = ?, updated_at = ?,
                sent_at = CASE WHEN ? = 'sent' THEN ? ELSE sent_at END
            WHERE id = ?
        """, (status, str(detail or "")[:1000], _utc_str(_utc_now()),
              status, _utc_str(_utc_now()), int(queue_id)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def retry_email_message(queue_id: int, error: str, max_attempts: int) -> None:
    """Return a failed claim to queued with exponential backoff, or fail it."""
    create_tables()
    _require_email_queue()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT attempts, max_attempts FROM email_queue WHERE id = ?",
            (int(queue_id),)).fetchone()
        if not row:
            conn.rollback()
            return
        attempts, cap = int(row[0]), int(row[1] or max_attempts or 3)
        delay = min(300, 2 ** max(0, attempts - 1))
        if attempts >= cap:
            cursor.execute("""
                UPDATE email_queue
                SET status = 'failed', last_error = ?, updated_at = ?
                WHERE id = ?
            """, (str(error or "")[:1000], _utc_str(_utc_now()), int(queue_id)))
        else:
            cursor.execute("""
                UPDATE email_queue
                SET status = 'queued', next_attempt_at = ?, last_error = ?,
                    updated_at = ?
                WHERE id = ?
            """, (time.time() + delay, str(error or "")[:1000],
                  _utc_str(_utc_now()), int(queue_id)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_email_queue_stats() -> dict:
    """Queue monitoring snapshot for admin/tests."""
    create_tables()
    if not email_queue_available():
        return {"queued": 0, "sending": 0, "sent": 0, "failed": 0,
                "suppressed": 0, "not_configured": 0, "total": 0,
                "oldest_queued_at": None, "available": False}
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT status, COUNT(*), MIN(created_at), MAX(updated_at)
            FROM email_queue GROUP BY status
        """).fetchall()
        stats = {"queued": 0, "sending": 0, "sent": 0, "failed": 0,
                 "suppressed": 0, "not_configured": 0, "total": 0,
                 "oldest_queued_at": None, "available": True}
        for status, count, oldest, newest in rows:
            stats[status] = int(count)
            stats["total"] += int(count)
            if status == "queued" and (stats["oldest_queued_at"] is None or (oldest or "") < stats["oldest_queued_at"]):
                stats["oldest_queued_at"] = oldest
        return stats
    finally:
        conn.close()


def get_teacher_certificate_queue(teacher_id: int) -> list[dict]:
    """Approved PASS exam results that still need separate certificate approval."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT s.id, s.name, c.id, c.title, es.id, es.total_awarded,
                   es.total_max, es.percentage, es.approved_at
            FROM exam_submissions es
            JOIN exam_papers ep ON ep.id = es.paper_id
            JOIN courses c ON c.id = ep.course_id
            JOIN students s ON s.id = es.student_id
            WHERE es.status = 'approved' AND es.result = 'PASS'
              AND (c.teacher_id = ? OR c.program_code IN (
                  SELECT program_code FROM teacher_program_permissions
                  WHERE teacher_id = ? AND program_code IS NOT NULL AND program_code != ''
              ))
              AND NOT EXISTS (
                  SELECT 1 FROM certificate_approvals ca
                  WHERE ca.student_id = s.id AND ca.course_id = c.id
                    AND ca.exam_submission_id = es.id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM certificates cert
                  WHERE cert.student_id = s.id AND cert.course_id = c.id
              )
            ORDER BY es.approved_at DESC, s.name
        """, (teacher_id, teacher_id))
        rows = cursor.fetchall()
    finally:
        conn.close()
    return [{
        "student_id": r[0], "student_name": r[1], "course_id": r[2],
        "course_title": r[3], "exam_submission_id": r[4],
        "total_awarded": r[5], "total_max": r[6], "percentage": r[7],
        "approved_at": r[8],
    } for r in rows]


def get_parent_final_exam_results(student_id: int) -> list[dict]:
    """Parent-safe view: only teacher-approved Final Exam results."""
    create_tables()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.title, ep.title, es.attempt_no, es.total_awarded,
                   es.total_max, es.percentage, es.result, es.approved_at
            FROM exam_submissions es
            JOIN exam_papers ep ON ep.id = es.paper_id
            JOIN courses c ON c.id = ep.course_id
            WHERE es.student_id = ? AND es.status = 'approved'
            ORDER BY es.approved_at DESC, es.id DESC
        """, (student_id,))
        rows = cursor.fetchall()
    finally:
        conn.close()
    return [{
        "course_title": r[0], "paper_title": r[1], "attempt_no": r[2],
        "total_awarded": r[3], "total_max": r[4], "percentage": r[5],
        "result": r[6], "approved_at": r[7],
    } for r in rows]
