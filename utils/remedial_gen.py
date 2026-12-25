"""Gemini-powered remedial content generation (Phase 2b R2).

Generates personalized level lessons and fresh retest quizzes from
anonymized evidence only — topic titles, question prompts, the student's
selected (wrong) answer text, correct answers and explanations. No
student names, IDs, emails or other PII are ever included in prompts.

All outputs are strictly validated; any API failure, malformed JSON or
invalid/duplicate question results in a safe fallback (None) so callers
can keep serving deterministic content.
"""

import difflib
import json
import re

from utils.ai_provider import call_gemini
from utils.config import get_config_value

LEVEL_NAMES = {1: "Basic", 2: "Intermediate", 3: "Advanced"}
RETEST_SIZE = 10
_RETEST_ATTEMPTS = 2
_DUP_RATIO = 0.85          # SequenceMatcher ratio for near-duplicate prompts
_DUP_JACCARD = 0.8         # token-overlap ratio for near-duplicate prompts


# ------------------------------------------------------------------
# Shared helpers
# ------------------------------------------------------------------

def _extract_json_payload(text):
    """Pull the first complete JSON value (object or array) from a response."""
    text = text or ""
    starts = [(text.find("{"), "{", "}"), (text.find("["), "[", "]")]
    starts = [(s, o, c) for s, o, c in starts if s != -1]
    if not starts:
        return None
    start, opener, closer = min(starts, key=lambda t: t[0])
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except ValueError:
                    return None
    return None


def _gemini_json(system_prompt, user_prompt):
    """Return (parsed_json, error). error is None on success."""
    api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
    if not api_key:
        return None, "configuration"
    try:
        text, error = call_gemini(
            api_key=api_key,
            system_prompt=system_prompt,
            contents=[{"role": "user", "parts": [{"text": user_prompt}]}],
        )
    except Exception:
        return None, "request"
    if error or not text:
        return None, error or "empty"
    data = _extract_json_payload(text)
    if data is None:
        return None, "malformed"
    return data, None


def _norm_prompt(text):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", (text or "").lower())).strip()


def _tokens(text):
    return set(_norm_prompt(text).split())


def is_duplicate_prompt(prompt, forbidden_norms, sequence_check=True):
    """True when prompt matches a forbidden prompt exactly or nearly.

    sequence_check=False relaxes the fuzzy SequenceMatcher rule — used
    for within-batch comparisons where legitimately distinct questions
    often share template phrasing (e.g. "What is X?" variants).
    """
    norm = _norm_prompt(prompt)
    if not norm:
        return True
    tokens = _tokens(prompt)
    for f_norm, f_tokens in forbidden_norms:
        if norm == f_norm:
            return True
        if f_tokens and tokens:
            union = tokens | f_tokens
            if union and len(tokens & f_tokens) / len(union) >= _DUP_JACCARD:
                return True
        if (sequence_check and f_norm
                and difflib.SequenceMatcher(None, norm, f_norm).ratio()
                >= _DUP_RATIO):
            return True
    return False


def _forbidden_index(prompts):
    return [(_norm_prompt(p), _tokens(p)) for p in prompts if p]


# ------------------------------------------------------------------
# Level lesson generation
# ------------------------------------------------------------------

def _validate_lesson(data, level):
    if not isinstance(data, dict):
        return None
    sections = data.get("sections")
    if not isinstance(sections, list) or not sections:
        return None
    clean_sections = []
    for s in sections:
        if not isinstance(s, dict):
            return None
        stype = s.get("type")
        text = str(s.get("text") or "").strip()
        if stype not in ("explanation", "example", "exercise") or not text:
            return None
        clean_sections.append({"type": stype, "text": text[:4000]})
    check = data.get("check")
    if not isinstance(check, dict):
        return None
    options = check.get("options")
    if not isinstance(options, list) or len(options) < 2:
        return None
    clean_options = []
    seen_ids = set()
    for opt in options:
        if isinstance(opt, dict):
            oid = str(opt.get("id", "")).strip()
            otext = str(opt.get("text", "")).strip()
        else:
            oid, otext = "", str(opt).strip()
        if not oid or not otext or oid in seen_ids:
            return None
        seen_ids.add(oid)
        clean_options.append({"id": oid, "text": otext[:500]})
    correct = str(check.get("correct_answer", "")).strip()
    if correct not in seen_ids:
        return None
    prompt = str(check.get("prompt") or "").strip()
    if not prompt:
        return None
    return {
        "level": level,
        "name": LEVEL_NAMES[level],
        "tagline": str(data.get("tagline") or "").strip()[:200],
        "title": str(data.get("title") or "").strip()[:200]
                 or f"{LEVEL_NAMES[level]} lesson",
        "sections": clean_sections,
        "resources": [],  # filled by caller with verified resources only
        "check": {
            "prompt": prompt[:1000],
            "options": clean_options,
            "correct_answer": correct,
            "explanation": str(check.get("explanation") or "").strip()[:2000],
            "source_question_id": None,
        },
    }


def _normalize_language(language):
    lang = str(language or "English").strip().lower()
    if lang in {"hi", "hindi"}:
        return "Hindi"
    if lang in {"mr", "marathi"}:
        return "Marathi"
    return "English"


def generate_level_lesson(context):
    """Generate one personalized lesson for a remedial level.

    context keys: topic_title, chapter_title, course_title, level,
    notes, important_concepts, evidence (list of missed-question dicts
    with prompt/selected_text/correct_text/explanation), resources
    (verified {type,title,url} only), language (English/Hindi/Marathi).
    Returns a validated lesson dict or None on any failure.
    """
    level = context.get("level")
    if level not in LEVEL_NAMES:
        return None
    language = _normalize_language(context.get("language"))
    evidence_lines = []
    for e in (context.get("evidence") or [])[:5]:
        evidence_lines.append(
            f"- Question: {e.get('prompt','')}\n"
            f"  Student chose: {e.get('selected_text','')}\n"
            f"  Correct answer: {e.get('correct_text','')}\n"
            f"  Explanation: {e.get('explanation','')}"
        )
    resource_lines = [
        f"- {r.get('type','link')}: {r.get('title','')} {r.get('url','')}".strip()
        for r in (context.get("resources") or [])[:6]
    ]
    system = (
        "You are an expert tutor writing remedial lesson content. "
        "Output ONLY a single JSON object - no markdown fences, no commentary. "
        f"Write all student-facing lesson text in {language}. Keep JSON keys/IDs unchanged."
    )
    prompt = f"""Write a {LEVEL_NAMES[level]}-level remedial lesson for the course topic
"{context.get('topic_title','')}" (chapter "{context.get('chapter_title','')}",
course "{context.get('course_title','')}").

Student evidence — questions they actually got wrong:
{chr(10).join(evidence_lines) or '- (general review)'}

Topic notes (reference material, may be incomplete):
{(context.get('notes') or '')[:3000]}

Important concepts: {(context.get('important_concepts') or '')[:500]}

Verified resources available (you may reference these titles only — never invent URLs):
{chr(10).join(resource_lines) or '- none'}

Return JSON with this exact shape:
{{
 "title": "short lesson title",
 "tagline": "one-line subtitle",
 "sections": [
   {{"type": "explanation", "text": "markdown text"}},
   {{"type": "example", "text": "markdown text with a fresh example"}},
   {{"type": "exercise", "text": "a practical exercise for the student"}}
 ],
 "check": {{
   "prompt": "one understanding-check MCQ about the SAME weak ideas (must NOT copy a question from the evidence list)",
   "options": [{{"id": "A", "text": "..."}}, {{"id": "B", "text": "..."}}, {{"id": "C", "text": "..."}}, {{"id": "D", "text": "..."}}],
   "correct_answer": "A",
   "explanation": "why the correct answer is right"
 }}
}}
Rules: simple student-friendly language; adapt to the specific mistakes above;
use NEW examples, never repeat the original lesson verbatim; the check must
have exactly 4 options and one unambiguous correct answer.
Student-facing language must match the requested language. Keep JSON keys/IDs unchanged."""
    data, error = _gemini_json(system, prompt)
    if error:
        return None
    lesson = _validate_lesson(data, level)
    if lesson is None:
        return None
    # Only verified resources are attached — generated text cannot add URLs.
    lesson["resources"] = [
        {"type": r.get("type", "link"), "title": r.get("title", ""),
         "url": r.get("url")}
        for r in (context.get("resources") or [])
    ]
    return lesson


# ------------------------------------------------------------------
# Fresh retest generation
# ------------------------------------------------------------------

def _validate_retest_question(q, position):
    """Normalize one generated MCQ or return None."""
    if not isinstance(q, dict):
        return None
    prompt = str(q.get("prompt") or "").strip()
    if not prompt or len(prompt) > 600:
        return None
    raw_options = q.get("options")
    texts = []
    if isinstance(raw_options, list):
        for opt in raw_options:
            if isinstance(opt, dict):
                texts.append(str(opt.get("text") or "").strip())
            else:
                texts.append(str(opt).strip())
    if len(texts) != 4 or any(not t or len(t) > 400 for t in texts):
        return None
    if len(set(t.lower() for t in texts)) != 4:
        return None
    correct = str(q.get("correct_answer") or "").strip().upper()
    if correct not in ("A", "B", "C", "D"):
        # also accept 1-4 or the option text itself
        if correct in ("1", "2", "3", "4"):
            correct = "ABCD"[int(correct) - 1]
        elif correct.lower() in [t.lower() for t in texts]:
            correct = "ABCD"[[t.lower() for t in texts].index(correct.lower())]
        else:
            return None
    explanation = str(q.get("explanation") or "").strip()
    if not explanation or len(explanation) > 2000:
        return None
    return {
        "prompt": prompt,
        "options": [
            {"id": "ABCD"[i], "text": texts[i]} for i in range(4)
        ],
        "correct_answer": correct,
        "explanation": explanation,
        "marks": 1,
        "position": position,
    }


def generate_retest_questions(context, forbidden_prompts):
    """Generate exactly 10 fresh, distinct MCQs for a remedial retest.

    context keys: topic_title, chapter_title, course_title, notes,
    important_concepts, evidence, resources (as in generate_level_lesson),
    language (English/Hindi/Marathi).
    forbidden_prompts: every question prompt the student could have seen -
    the original topic quiz AND all earlier remedial retests.
    Returns a list of 10 validated questions or None on any failure.
    """
    language = _normalize_language(context.get("language"))
    evidence_lines = []
    for e in (context.get("evidence") or [])[:8]:
        evidence_lines.append(
            f"- {e.get('prompt','')} (correct: {e.get('correct_text','')})"
        )
    system = (
        "You are an exam setter creating a fresh practice quiz. "
        "Output ONLY a JSON array of question objects - no markdown, no commentary. "
        f"Write all question prompts/options/explanations in {language}. Keep JSON keys/IDs unchanged."
    )
    forbidden = "\n".join(f"- {p}" for p in forbidden_prompts[:60]) or "- none"
    prompt = f"""Create exactly {RETEST_SIZE} NEW multiple-choice questions
(4 options each, exactly one correct) for the course topic
"{context.get('topic_title','')}" (chapter "{context.get('chapter_title','')}",
course "{context.get('course_title','')}"), targeting these weak areas the
student missed:
{chr(10).join(evidence_lines) or '- general topic mastery'}

Topic notes (reference):
{(context.get('notes') or '')[:2500]}

Important concepts: {(context.get('important_concepts') or '')[:400]}

HARD RULE — every question must be genuinely NEW. Do NOT reuse, reword,
paraphrase, or reorder options of ANY of these existing questions:
{forbidden}

Return a JSON array of {RETEST_SIZE} objects, each:
{{"prompt": "question text", "options": ["opt1","opt2","opt3","opt4"],
 "correct_answer": "A", "explanation": "why the correct option is right"}}
correct_answer must be A, B, C or D matching the option position.
Questions must be distinct from each other and test the weak concepts above.
Student-facing language must match the requested language."""

    forbidden_norms = _forbidden_index(forbidden_prompts)
    for _ in range(_RETEST_ATTEMPTS):
        data, error = _gemini_json(system, prompt)
        if error or not isinstance(data, list):
            continue
        accepted_norms = []
        questions = []
        ok = True
        for i, raw in enumerate(data[:RETEST_SIZE]):
            q = _validate_retest_question(raw, i)
            if q is None:
                ok = False
                break
            # Strict dedup vs every previously seen question; relaxed
            # dedup vs earlier questions in this same new batch.
            if (is_duplicate_prompt(q["prompt"], forbidden_norms)
                    or is_duplicate_prompt(
                        q["prompt"], accepted_norms, sequence_check=False)):
                ok = False
                break
            accepted_norms.append(
                (_norm_prompt(q["prompt"]), _tokens(q["prompt"])))
            questions.append(q)
        if ok and len(questions) == RETEST_SIZE:
            return questions
    return None
