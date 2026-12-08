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
- Exactly {EXAM_TOTAL_MARKS} total marks across all questions.
- Mix of question types: "mcq" (4 options, 2 marks each), "short"
  (5 marks each), "long" (10 marks each). Adjust counts so the marks sum
  to exactly {EXAM_TOTAL_MARKS}.
- Distribute questions across all chapters/modules — every one must appear.
- University-level difficulty appropriate for a final exam.

Each question object must have:
- "qtype": "mcq" | "short" | "long"
- "chapter": exact chapter or module title from the syllabus above
- "topic": the topic title it assesses (optional but preferred)
- "prompt": the question text
- "options": list of 4 strings (MCQ only)
- "answer_key": correct option letter "A"-"D" (MCQ only)
- "model_answer": concise ideal answer (required for short/long)
- "marking_guide": bullet-style marking scheme (required for short/long)
- "marks": integer marks for this question

Return a JSON array only."""


def _validate_exam_questions(raw: list) -> tuple[list[dict] | None, str | None]:
    """Validate the raw Gemini array. Returns (questions, error)."""
    if not isinstance(raw, list) or not raw:
        return None, "malformed"
    questions = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        qtype = item.get("qtype")
        if qtype not in QTYPE_LABELS:
            qtype = "mcq" if item.get("options") else "short"
        prompt = str(item.get("prompt") or item.get("question") or "").strip()
        if not prompt:
            continue
        marks = item.get("marks")
        if not isinstance(marks, int) or marks <= 0:
            marks = {"mcq": 2, "short": 5, "long": 10}.get(qtype, 2)
        q = {
            "qtype": qtype,
            "prompt": prompt,
            "marks": marks,
            "chapter_title": str(item.get("chapter") or "").strip() or None,
            "topic_title": str(item.get("topic") or "").strip() or None,
        }
        if qtype == "mcq":
            opts = item.get("options")
            if not (isinstance(opts, list) and len(opts) >= 2):
                continue
            q["options"] = [str(o) for o in opts[:4]]
            key = str(item.get("answer_key") or item.get("correct") or "").strip().upper()
            q["answer_key"] = key[:1] if key else None
            if not q["answer_key"]:
                continue
        else:
            model = str(item.get("model_answer") or item.get("answer") or "").strip()
            if not model:
                continue
            q["model_answer"] = model
            q["marking_guide"] = str(item.get("marking_guide") or "").strip() or None
        questions.append(q)
    if not questions:
        return None, "malformed"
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

    try:
        text, error = call_gemini(
            api_key=api_key,
            system_prompt=_SYSTEM,
            contents=[{"role": "user", "parts": [{"text":
                _build_prompt(course_title, syllabus, difficulty)}]}],
        )
    except Exception:
        return None, "network"
    if error or not text:
        return None, error or "provider"

    raw = _extract_json_array(text)
    if raw is None:
        return None, "malformed"
    questions, verr = _validate_exam_questions(raw)
    if verr:
        return None, verr
    return questions, None
