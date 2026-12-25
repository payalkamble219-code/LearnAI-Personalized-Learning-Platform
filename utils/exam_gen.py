"""AI Final Examination paper generation.

Generates a draft 70-mark exam paper from a course's actual syllabus using
the existing Gemini provider. Output is validated for structure and exact
mark total before being returned — nothing invalid is ever stored.

Generation NEVER publishes: papers are created as 'draft' via
database.data.create_exam_paper_draft and require explicit teacher approval.
"""

import json
import re

from utils.ai_provider import call_gemini
from utils.config import get_config_value
from utils.question_paper_gen import _extract_json_array

EXAM_TOTAL_MARKS = 70
EXAM_QUESTION_COUNT = 35
EXAM_QUESTION_MARKS = 2
GENERATION_MAX_RETRIES = 3
QTYPE_LABELS = {
    "mcq": "Multiple choice (4 options A-D)",
    "short": "Short answer (1-3 sentences)",
    "long": "Long answer (detailed, multi-part)",
}

_SYSTEM = (
    "You are an exam paper setter for a university learning platform. "
    "Output ONLY a JSON array of question objects — no markdown, no "
    "commentary."
)


def _syllabus_text(outline: list[dict]) -> str:
    """Compact syllabus listing for the prompt: chapters + topic titles."""
    parts = []
    for ch in outline or []:
        topics = ", ".join(
            t.get("title", "") for t in (ch.get("topics") or []) if t.get("title")
        )
        line = f"Chapter: {ch.get('title', '')}"
        if ch.get("learning_objectives"):
            line += f" — objectives: {str(ch['learning_objectives'])[:200]}"
        if topics:
            line += f" | Topics: {topics}"
        parts.append(line)
    return "\n".join(parts)[:12000]


def syllabus_fallback_text(course: dict) -> str:
    """Build syllabus prompt text for courses without structured
    chapters/topics (legacy courses store modules_json instead).

    Uses only existing course fields — module titles, description and
    learning objectives. Returns "" when nothing usable exists.
    """
    parts = []
    modules = course.get("modules") or []
    if isinstance(modules, str):
        try:
            modules = json.loads(modules)
        except (ValueError, TypeError):
            modules = []
    if isinstance(modules, list):
        for m in modules:
            if isinstance(m, dict):
                title = str(m.get("title") or "").strip()
            else:
                title = str(m).strip()
            if title:
                parts.append(f"Module: {title}")
    description = str(course.get("description") or "").strip()
    if description:
        parts.append(f"Course description: {description[:500]}")
    objectives = str(course.get("learning_objectives") or "").strip()
    if objectives:
        parts.append(f"Learning objectives: {objectives[:500]}")
    return "\n".join(parts)[:12000]


def _build_prompt(course_title: str, syllabus: str, difficulty: str) -> str:
    return f"""Create a final examination paper for the course "{course_title}"
(difficulty: {difficulty}).

Syllabus (cover EVERY chapter proportionally):
{syllabus}

Requirements:
- Exactly {EXAM_QUESTION_COUNT} questions.
- Every question must have "qtype": "mcq".
- Exactly four options A, B, C, and D for every question.
- Exactly 2 marks for every question.
- Exactly {EXAM_TOTAL_MARKS} total marks.
- No short-answer, long-answer, descriptive, or essay questions.
- Exactly one correct answer key for every question: "A", "B", "C", or "D".
- Distribute questions across all chapters/modules — every one must appear.
- University-level difficulty appropriate for a final exam.

Each question object must have:
- "qtype": "mcq"
- "chapter": exact chapter or module title from the syllabus above
- "topic": the topic title it assesses (optional but preferred)
- "prompt": the question text
- "options": exactly a list of 4 non-empty option strings
- "answer_key": exactly one correct option letter "A", "B", "C", or "D"
- "marks": integer 2

Return a JSON array only."""


def _validate_exam_questions(raw: list) -> tuple[list[dict] | None, str | None]:
    """Strictly validate an AI-generated 35-question MCQ Final Exam."""
    if not isinstance(raw, list):
        return None, "malformed"
    if len(raw) != EXAM_QUESTION_COUNT:
        return None, "question_count"
    questions = []
    for item in raw:
        if not isinstance(item, dict):
            return None, "malformed"
        if item.get("qtype") != "mcq":
            return None, "mixed_question_types"
        prompt = str(item.get("prompt") or item.get("question") or "").strip()
        if not prompt:
            return None, "malformed"
        marks = item.get("marks")
        if isinstance(marks, bool) or marks != EXAM_QUESTION_MARKS:
            return None, "invalid_marks"
        opts = item.get("options")
        if not isinstance(opts, list) or len(opts) != 4:
            return None, "invalid_options"
        if any(not isinstance(o, str) or not o.strip() for o in opts):
            return None, "invalid_options"
        normalized_opts = [str(o).strip().lower() for o in opts]
        if len(set(normalized_opts)) != len(opts):
            return None, "invalid_options"
        key = item.get("answer_key")
        if not isinstance(key, str) or not re.fullmatch(r"[A-D]", key.strip().upper()):
            return None, "invalid_answer_key"
        q = {
            "qtype": "mcq",
            "prompt": prompt,
            "marks": EXAM_QUESTION_MARKS,
            "chapter_title": str(item.get("chapter") or "").strip() or None,
            "topic_title": str(item.get("topic") or "").strip() or None,
            "options": [str(o).strip() for o in opts],
            "answer_key": key.strip().upper(),
        }
        questions.append(q)
    if sum(q["marks"] for q in questions) != EXAM_TOTAL_MARKS:
        return None, "marks_total"
    return questions, None


def generate_exam_questions(
    course_title: str,
    outline: list[dict],
    difficulty: str = "Mixed",
    fallback_syllabus: str = "",
) -> tuple[list[dict] | None, str | None]:
    """Return (questions, error). questions items carry chapter_title /
    topic_title strings for the caller to resolve to ids.

    ``fallback_syllabus`` (from syllabus_fallback_text) is used when the
    structured outline has no chapters — e.g. legacy courses whose syllabus
    lives in modules_json."""
    api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
    if not api_key:
        return None, "configuration"
    syllabus = _syllabus_text(outline) or str(fallback_syllabus or "").strip()
    if not syllabus:
        return None, "no_syllabus"
    if difficulty not in ("Easy", "Medium", "Hard", "Mixed"):
        difficulty = "Mixed"

    questions = None
    last_error = "provider"
    prompt = _build_prompt(course_title, syllabus, difficulty)
    for _ in range(GENERATION_MAX_RETRIES):
        try:
            text, error = call_gemini(
                api_key=api_key,
                system_prompt=_SYSTEM,
                contents=[{"role": "user", "parts": [{"text": prompt}]}],
            )
        except Exception:
            return None, "network"
        if error or not text:
            last_error = error or "provider"
            continue

        raw = _extract_json_array(text)
        if raw is None:
            last_error = "malformed"
            continue
        questions, verr = _validate_exam_questions(raw)
        if verr:
            last_error = verr
            continue
        break
    if questions is None:
        return None, last_error
    syllabus_chapters = []
    for chapter in outline or []:
        title = str(chapter.get("title") or "").strip()
        if title:
            syllabus_chapters.append(title)
    if syllabus_chapters:
        covered = {
            str(q.get("chapter_title") or "").strip().casefold()
            for q in questions
        }
        missing = [
            title for title in syllabus_chapters
            if title.casefold() not in covered
        ]
        if missing:
            return None, "syllabus_coverage"
    return questions, None
