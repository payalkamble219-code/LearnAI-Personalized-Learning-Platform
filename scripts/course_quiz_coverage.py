"""Read-only course-wise quiz/remedial coverage report."""
from __future__ import annotations

import argparse
from urllib.parse import urlparse

import psycopg


def _dsn_and_name(source: str, env: dict):
    if source == "production":
        dsn = env.get("DATABASE_URL", "").strip()
        forbidden = set()
    else:
        dsn = env.get("LEARNAI_PG_TEST_URL", "").strip()
        forbidden = {"neondb", "production", "prod", "learnai_prod"}
    if not dsn:
        raise RuntimeError(f"{source} PostgreSQL URL is not configured")
    parsed = urlparse(dsn)
    name = (parsed.path or "").rstrip("/").rsplit("/", 1)[-1].lower()
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.netloc:
        raise RuntimeError("invalid PostgreSQL URL")
    if source == "test" and name in forbidden:
        raise RuntimeError("refusing production database for test report")
    return dsn, name


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=("production", "test"), required=True)
    args = parser.parse_args()

    import os
    dsn, database_name = _dsn_and_name(args.source, os.environ)
    conn = psycopg.connect(dsn, autocommit=True, connect_timeout=10)
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT c.id,c.title,c.course_type,c.publication_status,c.is_active,
                   COUNT(DISTINCT t.id),
                   COUNT(DISTINCT r.id),
                   COUNT(DISTINCT q.id)
            FROM courses c
            LEFT JOIN course_chapters ch ON ch.course_id=c.id
            LEFT JOIN course_topics t ON t.chapter_id=ch.id AND t.is_active=1
            LEFT JOIN topic_resources r ON r.topic_id=t.id
            LEFT JOIN topic_quizzes q ON q.topic_id=t.id AND q.is_active=1
            WHERE c.is_active=1 AND c.publication_status='published'
            GROUP BY c.id,c.title,c.course_type,c.publication_status,c.is_active
            ORDER BY c.id
        """)
        print(f"source_database={database_name}")
        print("course_id|title|type|topics|complete_topics|standardized_quizzes|status")
        course_count = complete_resource_courses = standardized_courses = 0
        blocked = []
        for cid, title, course_type, pub, active, topic_count, resource_count, quiz_count in cur.fetchall():
            course_count += 1
            cur.execute("""
                WITH stats AS (
                    SELECT t.id topic_id,
                           COUNT(DISTINCT CASE WHEN lower(coalesce(r.category,''))='notes' THEN r.id END)>0 notes_ok,
                           COUNT(DISTINCT CASE WHEN lower(coalesce(r.category,''))='videos' THEN r.id END)>0 videos_ok,
                           COUNT(DISTINCT CASE WHEN lower(coalesce(r.category,''))='examples' THEN r.id END)>0 examples_ok,
                           COUNT(DISTINCT CASE WHEN lower(coalesce(r.category,''))='exercises' THEN r.id END)>0 exercises_ok,
                           COUNT(DISTINCT q.id)>0 quiz_ok,
                           COUNT(DISTINCT qq.id) question_count,
                           COALESCE(MAX(q.passing_pct),0) passing_pct
                    FROM course_topics t
                    JOIN course_chapters ch ON ch.id=t.chapter_id
                    LEFT JOIN topic_resources r ON r.topic_id=t.id
                    LEFT JOIN topic_quizzes q ON q.topic_id=t.id AND q.is_active=1
                    LEFT JOIN topic_quiz_questions qq ON qq.quiz_id=q.id
                    WHERE ch.course_id=%s AND t.is_active=1
                    GROUP BY t.id
                )
                SELECT COUNT(*) FILTER (WHERE notes_ok AND videos_ok AND examples_ok AND exercises_ok),
                       COUNT(*) FILTER (WHERE quiz_ok AND question_count=10 AND passing_pct>=80),
                       COUNT(*)
                FROM stats
            """, (cid,))
            complete_topics, standardized_topics, total_topics = cur.fetchone()
            if topic_count and complete_topics == topic_count:
                complete_resource_courses += 1
            if topic_count and standardized_topics == topic_count:
                standardized_courses += 1
            complete_topics = int(complete_topics or 0)
            standardized_topics = int(standardized_topics or 0)
            total_topics = int(total_topics or 0)
            if not total_topics:
                status = "BLOCKED: no topic conversion"
                blocked.append((cid, title, status))
            elif complete_topics != total_topics:
                status = "BLOCKED: incomplete resources"
                blocked.append((cid, title, status))
            elif standardized_topics != total_topics:
                status = "BLOCKED: quiz standardization"
                blocked.append((cid, title, status))
            else:
                status = "PASS"
            print(f"{cid}|{title}|{course_type}|{total_topics}|{complete_topics}|{standardized_topics}|{status}")
        print(f"TOTAL_PUBLISHED_ACTIVE={course_count}")
        print(f"COURSES_COMPLETE_RESOURCES={complete_resource_courses}")
        print(f"COURSES_STANDARDIZED_QUIZZES={standardized_courses}")
        print(f"COURSES_WORKING_REMEDIAL_RETEST={standardized_courses}")
        print(f"COURSES_BLOCKED={len(blocked)}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
