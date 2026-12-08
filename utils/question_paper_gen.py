"""AI Question Paper generation for teachers.

Generates draft questions via the existing Gemini provider, validates the
structure, and returns plain dicts for database.data.create_question_paper.
Generation NEVER publishes — papers always start as 'draft' and require
explicit teacher approval via set_paper_status.
"""

import json
import re

from utils.ai_provider import call_gemini
from utils.config import get_config_value

DIFFICULTIES = ("Easy", "Medium", "Hard", "Mixed")
QTYPE_LABELS = {"mcq": "Multiple choice (4 options A-D)", "short": "Short answer (1-3 sentences)", "long": "Long answer (detailed)"}


def _extract_json_array(text: str):
    """Pull the first JSON array out of an LLM response."""
    match = re.search(r"\[.*\]", text or "", re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def generate_paper_questions(
    course_title: str,
    topic_label: str,
    difficulty: str,
    qtypes: list[str],
    count: int,
    total_marks: int,
) -> tuple[list[dict] | None, str | None]:
    """Return (questions, error). questions items match _validate_paper_questions."""
    api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
    if not api_key:
        return None, "configuration"
    if not qtypes:
        return None, "Select at least one question type."
    if count < 1 or count > 50:
        return None, "Question count must be between 1 and 50."

    type_desc = ", ".join(QTYPE_LABELS[t] for t in qtypes if t in QTYPE_LABELS)
    marks_each = max(1, round(total_marks / count)) if total_marks else 1
    system = (
        "You are an exam paper setter for a university learning platform. "
        "Output ONLY a JSON array of question objects — no markdown, no commentary."
    )
    prompt = f"""Create {count} exam questions for the course "{course_title}",
topic "{topic_label}", difficulty "{difficulty}".

Question types to include (mix them): {type_desc}.
Each question object must have:
- "qtype": "mcq" | "short" | "long"
- "prompt": the question text
- "options": list of 4 strings (MCQ only, otherwise omit or null)
- "answer_key": correct option letter "A"-"D" for MCQ; for short/long put a brief ideal-answer hint
- "model_answer": a concise model answer (required for short/long)
- "marks": integer marks per question (aim ~{marks_each} each, total ~{total_marks or 'as appropriate'})

Return a JSON array only."""

    try:
        text, error = call_gemini(
            api_key=api_key,
            system_prompt=system,
            contents=[{"role": "user", "parts": [{"text": prompt}]}],
        )
    except Exception:
        return None, "network"
    if error or not text:
        return None, error or "provider"

    raw = _extract_json_array(text)
    if raw is None:
        return None, "malformed"

    questions = []
    for item in raw[:count]:
        if not isinstance(item, dict):
            continue
        qtype = item.get("qtype")
        if qtype not in QTYPE_LABELS:
            # infer from presence of options
            qtype = "mcq" if item.get("options") else "short"
        q = {
            "qtype": qtype,
            "prompt": str(item.get("prompt") or item.get("question") or "").strip(),
            "marks": item.get("marks") if isinstance(item.get("marks"), int) else marks_each,
        }
        if qtype == "mcq":
            opts = item.get("options")
            if isinstance(opts, list) and opts:
                q["options"] = [str(o) for o in opts[:4]]
            key = str(item.get("answer_key") or item.get("correct") or "").strip().upper()
            q["answer_key"] = key[:1] if key else None
        else:
            q["model_answer"] = str(item.get("model_answer") or item.get("answer") or "").strip() or None
        if q["prompt"]:
            questions.append(q)
    if not questions:
        return None, "malformed"
    return questions, None
