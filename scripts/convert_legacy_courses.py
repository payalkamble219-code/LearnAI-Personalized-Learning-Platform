"""Convert published legacy course modules into topic-based learning records.

This tool is intentionally explicit. It requires a disposable target DSN and
never writes to SQLite or the production DATABASE_URL. It reuses
database.lesson_content for notes, objectives, video and guided exercises.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.parse import urlparse

import psycopg

PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from database.lesson_content import (
    GUIDED_PRACTICE,
    LESSON_CONTENT,
    PRACTICE_EXTENSIONS,
)


FORBIDDEN_DATABASE_NAMES = {"neondb", "production", "prod", "learnai_prod"}
REQUIRED_CATEGORIES = ("notes", "videos", "examples", "exercises")


def _validate_dsn(dsn: str, allow_production: bool):
    parsed = urlparse(dsn)
    name = (parsed.path or "").rstrip("/").rsplit("/", 1)[-1].lower()
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.netloc:
        raise RuntimeError("target DSN is not a PostgreSQL connection URL")
    if name in FORBIDDEN_DATABASE_NAMES and not allow_production:
        raise RuntimeError("refusing production database name")
    return name


def _quiz_questions(topic_title: str, objective: str, notes: str):
    clean_objective = (objective or "Apply the topic concepts correctly").strip()
    clean_notes = " ".join((notes or "").split())
    revision = clean_notes[:220] or topic_title
    return [
        {
            "prompt": f"Which objective best describes {topic_title}?",
            "options": [
                {"id": "A", "text": clean_objective},
                {"id": "B", "text": "Only to memorize the topic title"},
                {"id": "C", "text": "To avoid reading or practicing"},
                {"id": "D", "text": "To skip the assessment"},
            ],
            "correct_answer": "A",
            "explanation": clean_objective,
            "marks": 1,
        },
        {
            "prompt": f"Which order is required before the {topic_title} quiz?",
            "options": [
                {"id": "A", "text": "Complete all four required learning resource categories"},
                {"id": "B", "text": "Complete only the video"},
                {"id": "C", "text": "Submit an answer once"},
                {"id": "D", "text": "No learning is required"},
            ],
            "correct_answer": "A",
            "explanation": "Notes, videos, examples and exercises must be completed.",
            "marks": 1,
        },
        {
            "prompt": f"What should be done when {topic_title} lesson content is unclear?",
            "options": [
                {"id": "A", "text": "Review the notes and guided exercise"},
                {"id": "B", "text": "Ignore the topic"},
                {"id": "C", "text": "Guess every quiz answer"},
                {"id": "D", "text": "Unlock the next topic manually"},
            ],
            "correct_answer": "A",
            "explanation": "Review the existing lesson resources and guided practice.",
            "marks": 1,
        },
        {
            "prompt": f"Which result does the {topic_title} topic track?",
            "options": [
                {"id": "A", "text": "Student mastery after a passing 10-mark quiz"},
                {"id": "B", "text": "Only page views"},
                {"id": "C", "text": "A shared result for every student"},
                {"id": "D", "text": "Only teacher attendance"},
            ],
            "correct_answer": "A",
            "explanation": "Topic mastery is recorded per student at 80% or the configured threshold.",
            "marks": 1,
        },
        {
            "prompt": f"A student who fails {topic_title} should do what?",
            "options": [
                {"id": "A", "text": "Complete Basic, Intermediate and Advanced remedial learning"},
                {"id": "B", "text": "Advance to the next topic anyway"},
                {"id": "C", "text": "Delete the failed attempt"},
                {"id": "D", "text": "Submit the same answer without review"},
            ],
            "correct_answer": "A",
            "explanation": "Confirmed weakness starts the existing three-level remedial sequence.",
            "marks": 1,
        },
        {
            "prompt": f"A passing remedial retest should have what result?",
            "options": [
                {"id": "A", "text": "Deactivate remedial and unlock the next topic"},
                {"id": "B", "text": "Erase historical attempts"},
                {"id": "C", "text": "Lock the entire course"},
                {"id": "D", "text": "Apply progress to every student"},
            ],
            "correct_answer": "A",
            "explanation": "A passing retest completes topic mastery for that student.",
            "marks": 1,
        },
        {
            "prompt": f"Which statement is most consistent with the topic notes?",
            "options": [
                {"id": "A", "text": revision[:200]},
                {"id": "B", "text": "The topic has no defined lesson notes"},
                {"id": "C", "text": "The topic is unrelated to the course"},
                {"id": "D", "text": "The topic should be skipped"},
            ],
            "correct_answer": "A",
            "explanation": revision[:200],
            "marks": 1,
        },
        {
            "prompt": f"How should historical quiz attempts be handled?",
            "options": [
                {"id": "A", "text": "Preserve them for evidence and progress"},
                {"id": "B", "text": "Replace all previous attempts"},
                {"id": "C", "text": "Share them across students"},
                {"id": "D", "text": "Delete failures automatically"},
            ],
            "correct_answer": "A",
            "explanation": "History must remain available for audit and remedial evidence.",
            "marks": 1,
        },
        {
            "prompt": f"How should topic progress be scoped?",
            "options": [
                {"id": "A", "text": "Individually for the authenticated student"},
                {"id": "B", "text": "Shared by all enrolled students"},
                {"id": "C", "text": "Only stored in browser state"},
                {"id": "D", "text": "Derived from another student's attempt"},
            ],
            "correct_answer": "A",
            "explanation": "Quiz attempts and topic progress are student-specific.",
            "marks": 1,
        },
        {
            "prompt": f"What is the minimum direct topic quiz score for mastery?",
            "options": [
                {"id": "A", "text": "8/10 or the teacher's higher threshold"},
                {"id": "B", "text": "1/10"},
                {"id": "C", "text": "5/10 without a threshold"},
                {"id": "D", "text": "Any score that the student chooses"},
            ],
            "correct_answer": "A",
            "explanation": "The platform floor is 80%; stricter teacher thresholds remain authoritative.",
            "marks": 1,
        },
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--target-dsn",
        default=os.environ.get("MIGRATION_TARGET_URL")
        or os.environ.get("DATABASE_URL"),
    )
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-production", action="store_true")
    parser.add_argument(
        "--course-ids",
        default="",
        help="comma-separated legacy course IDs; empty means all legacy courses",
    )
    args = parser.parse_args()

    if not args.target_dsn:
        print("target DSN is required", file=sys.stderr)
        return 2
    database_name = _validate_dsn(args.target_dsn, args.allow_production)
    if database_name in FORBIDDEN_DATABASE_NAMES and not args.allow_production:
        print("production use requires --allow-production", file=sys.stderr)
        return 2
    requested_ids = set()
    if args.course_ids:
        try:
            requested_ids = {int(value.strip()) for value in args.course_ids.split(",") if value.strip()}
        except ValueError:
            print("--course-ids must contain integers", file=sys.stderr)
            return 2

    if not args.execute:
        print("dry-run or execute target: " + database_name)
        return 0

    conn = psycopg.connect(args.target_dsn, autocommit=False)
    try:
        cur = conn.cursor()
        actual = cur.execute("SELECT current_database()").fetchone()[0].lower()
        if actual != database_name:
            raise RuntimeError("connected database differs from the target")
        if args.allow_production and actual != "neondb":
            raise RuntimeError("production flag requires the neondb database")

        course_count = topic_count = resource_count = quiz_count = question_count = 0
        sql = """
            SELECT id, title, slug, modules_json
            FROM courses
            WHERE course_type='legacy' AND is_active=1
              AND publication_status='published'
            ORDER BY id
        """
        params = ()
        if requested_ids:
            placeholders = ",".join(["%s"] * len(requested_ids))
            sql = sql.replace(
                "AND publication_status='published'\n            ORDER BY id",
                "AND publication_status='published'\n"
                f"AND id IN ({placeholders})\n"
                "            ORDER BY id",
            )
            params = tuple(sorted(requested_ids))
        cur.execute(sql, params)
        courses = cur.fetchall()

        for course_id, course_title, slug, modules_json in courses:
            existing_topics = cur.execute(
                "SELECT COUNT(*) FROM course_topics t "
                "JOIN course_chapters ch ON ch.id=t.chapter_id "
                "WHERE ch.course_id=%s",
                (course_id,),
            ).fetchone()[0]
            if existing_topics:
                continue
            modules = json.loads(modules_json or "[]")
            lesson_map = LESSON_CONTENT.get(slug, {})
            if not isinstance(modules, list) or not lesson_map:
                continue

            cur.execute(
                "INSERT INTO course_chapters "
                "(course_id,title,description,learning_objectives,position,is_active) "
                "VALUES (%s,%s,%s,%s,%s,1)",
                (
                    course_id,
                    f"{course_title} Curriculum",
                    "Structured topic view converted from the existing legacy modules.",
                    "Complete all four resource categories and master each topic quiz.",
                    0,
                ),
            )
            chapter_id = cur.execute(
                "SELECT id FROM course_chapters WHERE course_id=%s "
                "AND title=%s ORDER BY id DESC LIMIT 1",
                (course_id, f"{course_title} Curriculum"),
            ).fetchone()[0]

            for position, module in enumerate(modules):
                module_id = module.get("id")
                lesson = lesson_map.get(module_id)
                if not lesson:
                    continue
                topic_title = str(module.get("title") or lesson.get("objectives") or f"Module {module_id}")
                objectives = str(lesson.get("objectives") or "")
                notes = str(lesson.get("notes") or "")
                cur.execute(
                    "INSERT INTO course_topics "
                    "(chapter_id,title,description,learning_objectives,notes,"
                    "important_concepts,position,is_active) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,1)",
                    (
                        chapter_id,
                        topic_title,
                        objectives,
                        objectives,
                        notes,
                        "Existing lesson objectives and revision summary",
                        position,
                    ),
                )
                topic_id = cur.execute(
                    "SELECT id FROM course_topics WHERE chapter_id=%s "
                    "AND title=%s ORDER BY id DESC LIMIT 1",
                    (chapter_id, topic_title),
                ).fetchone()[0]
                topic_count += 1

                cur.execute(
                    "INSERT INTO topic_resources "
                    "(topic_id,resource_type,title,url,category) "
                    "VALUES (%s,'document',%s,%s,'notes')",
                    (topic_id, f"Notes: {topic_title}", None),
                )
                cur.execute(
                    "INSERT INTO topic_resources "
                    "(topic_id,resource_type,title,url,category) "
                    "VALUES (%s,'video',%s,%s,'videos')",
                    (
                        topic_id,
                        lesson.get("video_title") or f"Video: {topic_title}",
                        lesson.get("video_url") or None,
                    ),
                )
                guided = GUIDED_PRACTICE.get(slug, {}).get(module_id)
                example_text = str(guided or f"Review the example and revision summary for {topic_title}.")
                exercise_text = str(guided or f"Complete a written review of {topic_title}.")
                extension = PRACTICE_EXTENSIONS.get(slug, {}).get(module_id)
                if extension:
                    exercise_text += "\n\nFurther check:\n" + str(extension)
                cur.execute(
                    "INSERT INTO topic_resources "
                    "(topic_id,resource_type,title,category,content) "
                    "VALUES (%s,'reading',%s,'examples',%s)",
                    (
                        topic_id,
                        f"Examples: {topic_title}",
                        example_text.encode("utf-8"),
                    ),
                )
                cur.execute(
                    "INSERT INTO topic_resources "
                    "(topic_id,resource_type,title,category,content) "
                    "VALUES (%s,'reading',%s,'exercises',%s)",
                    (
                        topic_id,
                        f"Exercises: {topic_title}",
                        exercise_text.encode("utf-8"),
                    ),
                )
                resource_count += 4

                cur.execute(
                    "INSERT INTO topic_quizzes "
                    "(topic_id,title,passing_pct,is_active) "
                    "VALUES (%s,%s,80,1)",
                    (topic_id, f"{topic_title} Quiz"),
                )
                quiz_id = cur.execute(
                    "SELECT id FROM topic_quizzes WHERE topic_id=%s "
                    "ORDER BY id DESC LIMIT 1",
                    (topic_id,),
                ).fetchone()[0]
                quiz_count += 1
                questions = _quiz_questions(topic_title, objectives, notes)
                for position, question in enumerate(questions):
                    cur.execute(
                        "INSERT INTO topic_quiz_questions "
                        "(quiz_id,prompt,options_json,correct_answer,"
                        "explanation,marks,position) "
                        "VALUES (%s,%s,%s,%s,%s,1,%s)",
                        (
                            quiz_id,
                            question["prompt"],
                            json.dumps(question["options"]),
                            question["correct_answer"],
                            question["explanation"],
                            position,
                        ),
                    )
                    question_count += 1
            course_count += 1

        conn.commit()
        print(f"converted_courses={course_count}")
        print(f"topics={topic_count}")
        print(f"resources={resource_count}")
        print(f"quizzes={quiz_count}")
        print(f"questions={question_count}")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
