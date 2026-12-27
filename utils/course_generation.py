import copy
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections.abc import Callable

import requests

from utils.config import get_config_value
from utils.ai_provider import GEMINI_MODELS


_CODE_TRACKS = {
    "python",
    "java",
    "machine learning",
    "deep learning",
    "generative ai",
    "data analytics",
}
_TRANSIENT_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_CHAPTER_REPAIR_ATTEMPTS = 2
_COURSE_BATCH_SIZE = 2
_COURSE_BATCH_WORKERS = 4
_COURSE_GENERATION_MODELS = (
    "gemini-3.5-flash-lite",
    *(model for model in GEMINI_MODELS if model != "gemini-3.5-flash-lite"),
)


def _chapter_errors(
    chapter: object,
    chapter_number: int,
    skill_track: str | None,
) -> list[str]:
    context = f"Chapter {chapter_number}"
    if not isinstance(chapter, dict) or not str(chapter.get("title", "")).strip():
        return [f"{context} needs a title."]
    topics = chapter.get("topics")
    if not isinstance(topics, list) or not 3 <= len(topics) <= 5:
        return [f"{context} must contain three to five topics."]

    errors = []
    question_count = 0
    exercise_count = 0
    for topic_number, topic in enumerate(topics, start=1):
        topic_context = f"{context}, topic {topic_number}"
        if not isinstance(topic, dict) or not str(topic.get("title", "")).strip():
            errors.append(f"{topic_context} needs a title.")
            continue
        notes = str(topic.get("notes", "")).strip()
        normalized_notes = notes.casefold()
        if len(notes) < 100:
            errors.append(f"{topic_context} needs detailed teaching notes.")
        if (
            "example" not in normalized_notes
            or not any(marker in normalized_notes for marker in (
                "expected output", "sample output", "expected result"
            ))
            or not any(marker in normalized_notes for marker in (
                "real-world", "real world", "practical application", "in practice"
            ))
        ):
            errors.append(
                f"{topic_context} notes need an example, an expected result, "
                "and a real-world connection."
            )
        if (
            skill_track
            and skill_track.strip().casefold() in _CODE_TRACKS
            and notes.count("```") < 2
        ):
            errors.append(f"{topic_context} needs a fenced code example and output.")

        questions = topic.get("quiz_questions")
        if not isinstance(questions, list):
            errors.append(f"{topic_context} needs a quiz question list.")
            questions = []
        question_count += len(questions)
        for question in questions:
            if not isinstance(question, dict):
                errors.append(f"{topic_context} contains an invalid quiz question.")
                continue
            options = question.get("options")
            if isinstance(options, dict):
                options = [
                    {"id": str(option_id), "text": str(option_text)}
                    for option_id, option_text in options.items()
                ]
            if not isinstance(options, list) or len(options) != 4:
                errors.append(
                    f"{topic_context} quiz questions must have exactly four options."
                )
                continue
            option_ids = {
                str(option.get("id", "")).strip()
                for option in options
                if isinstance(option, dict) and str(option.get("text", "")).strip()
            }
            if (
                len(option_ids) != 4
                or "" in option_ids
                or str(question.get("correct_answer", "")).strip() not in option_ids
                or not str(question.get("prompt", "")).strip()
                or not str(question.get("explanation", "")).strip()
            ):
                errors.append(f"{topic_context} contains an invalid quiz question.")

        exercises = topic.get("exercises")
        if not isinstance(exercises, list):
            errors.append(f"{topic_context} needs a practical exercise list.")
            exercises = []
        exercise_count += len(exercises)
        for exercise in exercises:
            if (
                not isinstance(exercise, dict)
                or not str(exercise.get("title", "")).strip()
                or not str(exercise.get("task", "")).strip()
                or not str(exercise.get("difficulty", "")).strip()
                or not str(exercise.get("expected_output", "")).strip()
            ):
                errors.append(
                    f"{topic_context} exercises need a title, task, difficulty, "
                    "and expected output."
                )
    if question_count < 5:
        errors.append(f"{context} must contain at least five quiz questions.")
    if exercise_count < 3:
        errors.append(f"{context} must contain at least three exercises.")
    return errors


def _topic_errors(
    topic: object,
    topic_number: int,
    skill_track: str | None,
) -> list[str]:
    errors = _chapter_errors(
        {
            "title": f"Topic validation {topic_number}",
            "topics": [topic],
        },
        0,
        skill_track,
    )
    return [
        error for error in errors
        if error not in {
            "Chapter 0 must contain at least five quiz questions.",
            "Chapter 0 must contain at least three exercises.",
        }
    ]


def _project_errors(project: object) -> list[str]:
    if not isinstance(project, dict):
        return ["The course needs a structured final project."]
    errors = []
    for field in ("requirements", "implementation_steps", "complete_code", "sample_output"):
        if not project.get(field):
            errors.append(f"The final project needs {field.replace('_', ' ')}.")
    return errors


def _expected_chapter_count(
    skill_track: str | None,
    course_title: str | None,
) -> int | None:
    if (
        skill_track
        and skill_track.strip().casefold() == "python"
        and course_title
        and "python programming fundamentals" in course_title.casefold()
    ):
        return 8
    return None


def validate_course_outline(
    outline: object,
    skill_track: str | None = None,
    course_title: str | None = None,
) -> dict:
    if not isinstance(outline, dict):
        raise ValueError("The AI response must be a JSON object.")
    chapters = outline.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        raise ValueError("The AI response contained no usable chapters.")
    expected_count = _expected_chapter_count(skill_track, course_title)
    if expected_count is not None and len(chapters) != expected_count:
        raise ValueError(
            "Python Programming Fundamentals must preserve its eight-module structure."
        )
    errors = [
        error
        for number, chapter in enumerate(chapters, start=1)
        for error in _chapter_errors(chapter, number, skill_track)
    ]
    errors.extend(_project_errors(outline.get("final_project")))
    if skill_track and skill_track.strip().casefold() in _CODE_TRACKS:
        project = outline.get("final_project")
        if isinstance(project, dict) and not str(project.get("complete_code", "")).strip():
            errors.append("The final project needs complete working code.")
    if errors:
        raise ValueError(errors[0])
    return outline


def prepare_outline_for_storage(outline: dict) -> list[dict]:
    """Map exercises and the capstone into fields already persisted by LearnAI."""
    stored_chapters = copy.deepcopy(outline["chapters"])
    for chapter in stored_chapters:
        for topic in chapter["topics"]:
            exercises = topic.pop("exercises", [])
            if exercises:
                section = ["\n\n### Practical exercises"]
                for exercise in exercises:
                    section.extend([
                        f"\n#### {exercise['title']} ({exercise['difficulty']})",
                        exercise["task"],
                        f"**Expected output / result:** {exercise['expected_output']}",
                    ])
                    if exercise.get("hint"):
                        section.append(f"**Hint:** {exercise['hint']}")
                topic["notes"] = str(topic.get("notes", "")).rstrip() + "\n" + "\n\n".join(section)

    project = outline.get("final_project")
    if project:
        last_topics = stored_chapters[-1].get("topics", [])
        if not last_topics:
            raise ValueError("The final chapter needs a topic for its project.")
        project_lines = ["\n\n## Course final project"]
        for label, field in (
            ("Requirements", "requirements"),
            ("Implementation steps", "implementation_steps"),
            ("Complete code", "complete_code"),
            ("Sample output", "sample_output"),
        ):
            value = project[field]
            if isinstance(value, list):
                value = "\n".join(f"- {item}" for item in value)
            project_lines.append(f"\n### {label}\n{value}")
        last_topics[-1]["notes"] = (
            str(last_topics[-1].get("notes", "")).rstrip()
            + "\n"
            + "\n".join(project_lines)
        )
    return stored_chapters


def _read_integer_setting(name: str, default: int, minimum: int, maximum: int) -> int:
    raw_value = get_config_value(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as error:
        raise RuntimeError(f"{name} must be an integer between {minimum} and {maximum}.") from error
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _read_float_setting(name: str, default: float, minimum: float, maximum: float) -> float:
    raw_value = get_config_value(name, str(default)).strip()
    try:
        value = float(raw_value)
    except ValueError as error:
        raise RuntimeError(f"{name} must be a number between {minimum} and {maximum}.") from error
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _request_model_json(
    model_name: str,
    contents: list[dict],
    api_key: str,
    read_timeout: int,
    max_retries: int,
    backoff_seconds: float,
    retry_read_timeout: bool = True,
) -> dict:
    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent"
    )
    request_payload = {
        "systemInstruction": {
            "parts": [{
                "text": (
                    "You create accurate, detailed teaching materials. "
                    "Never invent external links or claim media is verified. "
                    "Follow the requested JSON shape exactly."
                )
            }]
        },
        "contents": contents,
        "generationConfig": {"responseMimeType": "application/json"},
    }

    for attempt in range(max_retries + 1):
        try:
            response = requests.post(
                endpoint,
                json=request_payload,
                headers={"x-goog-api-key": api_key},
                timeout=(5, read_timeout),
            )
        except requests.ReadTimeout:
            if not retry_read_timeout:
                raise
            if attempt >= max_retries:
                raise
            time.sleep(backoff_seconds * (2 ** attempt))
            continue
        except (requests.Timeout, requests.ConnectionError):
            if attempt >= max_retries:
                raise
            time.sleep(backoff_seconds * (2 ** attempt))
            continue
        except requests.RequestException:
            raise

        if response.status_code in _TRANSIENT_HTTP_STATUS_CODES:
            try:
                response.raise_for_status()
            except requests.RequestException:
                if attempt >= max_retries:
                    raise
                time.sleep(backoff_seconds * (2 ** attempt))
                continue
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Gemini returned a non-object response.")
        candidates = payload.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ValueError("Gemini returned no course content.")
        candidate = candidates[0]
        content = candidate.get("content") if isinstance(candidate, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise ValueError("Gemini returned malformed course content.")
        response_text = "".join(
            part["text"]
            for part in parts
            if isinstance(part, dict)
            and isinstance(part.get("text"), str)
            and part["text"].strip()
            and not part.get("thought")
        ).strip()
        if not response_text:
            raise ValueError("Gemini returned empty course content.")
        parsed = json.loads(response_text)
        if not isinstance(parsed, dict):
            raise ValueError("Gemini course content must be a JSON object.")
        return parsed
    raise RuntimeError("Gemini request retries were exhausted.")


def _repair_chapter(
    model_name: str,
    chapter: object,
    chapter_number: int,
    errors: list[str],
    context: str,
    skill_track: str | None,
    api_key: str,
    read_timeout: int,
    max_retries: int,
    backoff_seconds: float,
) -> dict:
    if not isinstance(chapter, dict) or not isinstance(chapter.get("topics"), list):
        repair_prompt = f"""Generate only the missing or invalid Chapter {chapter_number}. Return a JSON object with exactly one top-level key, "chapter", containing that chapter.
It must include 3 to 5 topics, at least 5 valid four-option MCQs, at least 3 practical exercises, detailed teaching notes, code examples and expected outputs.
Each topic object must use EXACTLY these keys: "title", "notes" (SUBSTANTIAL teaching notes of at least 300 words covering concept, syntax, semantics, common mistakes, with at least two fenced code blocks each followed by expected output, and literally containing an "Example" section, an "Expected output"/"Expected result" line, and a "Real-world"/"practical application" sentence), "examples" (one complete practical program: full runnable source code in a fenced block, exact expected output, and a paragraph explaining how it works), "quiz_questions" (array of EXACTLY 10 objects with "prompt", "options" as exactly 4 objects having keys "id" ("A"-"D") and "text", "correct_answer" ("A"-"D"), "explanation", and "marks" 1), "quiz_passing_pct" (integer 80), "quiz_time_limit_minutes" (integer 15), and "exercises" (array of objects with "title", "task", "difficulty", "expected_output", optional "hint"). Put quiz questions and exercises inside each topic, never at chapter level; never use a "content" key.
Course context:
{context}
Validation errors:
{json.dumps(errors, ensure_ascii=False)}
Return only valid JSON."""
        for _ in range(_CHAPTER_REPAIR_ATTEMPTS):
            repaired = _request_model_json(
                model_name,
                [{"role": "user", "parts": [{"text": repair_prompt}]}],
                api_key, read_timeout, max_retries, backoff_seconds,
            )
            replacement = repaired.get("chapter")
            replacement_errors = _chapter_errors(
                replacement, chapter_number, skill_track
            )
            if not replacement_errors and isinstance(replacement, dict):
                return replacement
            repair_prompt = f"""Repair only Chapter {chapter_number} and return it under the "chapter" key in a JSON object. Correct these issues:
{json.dumps(replacement_errors, ensure_ascii=False)}
Course context:
{context}
Existing chapter:
{json.dumps(replacement, ensure_ascii=False)}
Return only valid JSON."""
        raise ValueError(
            f"Chapter {chapter_number} remained incomplete after targeted repair."
        )

    working_chapter = copy.deepcopy(chapter)
    for _ in range(_CHAPTER_REPAIR_ATTEMPTS):
        topics = working_chapter["topics"]
        targeted: dict[int, list[str]] = {}
        for index, topic in enumerate(topics):
            topic_errors = _topic_errors(topic, index + 1, skill_track)
            if topic_errors:
                targeted[index] = topic_errors

        quiz_total = sum(
            len(topic.get("quiz_questions", []))
            for topic in topics if isinstance(topic, dict)
        )
        if quiz_total < 5:
            for index in sorted(
                range(len(topics)),
                key=lambda item: len(topics[item].get("quiz_questions", []))
                if isinstance(topics[item], dict) else 0,
            ):
                targeted.setdefault(index, []).append(
                    f"Add enough valid MCQ questions to bring the chapter total "
                    f"from {quiz_total} to at least 5."
                )
                quiz_total += max(
                    1,
                    5 - sum(
                        len(topic.get("quiz_questions", []))
                        for topic in topics if isinstance(topic, dict)
                    ),
                )
                break

        exercise_total = sum(
            len(topic.get("exercises", []))
            for topic in topics if isinstance(topic, dict)
        )
        if exercise_total < 3:
            for index in sorted(
                range(len(topics)),
                key=lambda item: len(topics[item].get("exercises", []))
                if isinstance(topics[item], dict) else 0,
            ):
                targeted.setdefault(index, []).append(
                    f"Add enough valid practical exercises to bring the chapter "
                    f"total from {exercise_total} to at least 3."
                )
                break

        if not targeted:
            return working_chapter

        repair_targets = [
            {
                "topic_index": index,
                "issues": topic_issues,
                "topic": topics[index],
            }
            for index, topic_issues in targeted.items()
        ]
        repair_prompt = f"""Repair only the listed topics in Chapter {chapter_number}. Do not regenerate the chapter or course.
Return a JSON object with a "topic_repairs" array. Each entry must contain the same zero-based topic_index and a complete corrected "topic" object.
Every corrected topic must use EXACTLY these keys: "title", "notes" (SUBSTANTIAL teaching notes of at least 300 words covering concept, syntax, semantics, common mistakes, with at least two fenced code blocks each followed by expected output, and literally containing an "Example" section, an "Expected output"/"Expected result" line, and a "Real-world"/"practical application" sentence), "examples" (one complete practical program: full runnable source code in a fenced block, exact expected output, and a paragraph explaining how it works), "quiz_questions" (array of EXACTLY 10 objects with "prompt", "options" as exactly 4 objects having keys "id" ("A"-"D") and "text", "correct_answer" ("A"-"D"), "explanation", and "marks" 1), "quiz_passing_pct" (integer 80), "quiz_time_limit_minutes" (integer 15), and "exercises" (array of objects with "title", "task", "difficulty", "expected_output", optional "hint"). Never use a "content" key and never place quiz questions or exercises at chapter level.
Every corrected topic needs detailed explanation notes, an example, expected output, a real-world use, at least one valid exercise, and valid MCQs as needed. Programming code examples must be fenced and include expected output.
The entire chapter must end with at least 5 valid four-option MCQs and 3 practical exercises.
Course context:
{context}
Chapter title: {working_chapter.get("title", "")}
Topics to repair:
{json.dumps(repair_targets, ensure_ascii=False)}
Return only valid JSON."""
        repaired = _request_model_json(
            model_name,
            [{"role": "user", "parts": [{"text": repair_prompt}]}],
            api_key, read_timeout, max_retries, backoff_seconds,
        )
        replacements = repaired.get("topic_repairs")
        if not isinstance(replacements, list):
            raise ValueError(
                f"Chapter {chapter_number} topic repair returned an invalid response."
            )
        for item in replacements:
            if not isinstance(item, dict):
                continue
            index = item.get("topic_index")
            topic = item.get("topic")
            if type(index) is int and 0 <= index < len(topics) and isinstance(topic, dict):
                working_chapter["topics"][index] = topic
        errors = _chapter_errors(
            working_chapter, chapter_number, skill_track
        )
        if not errors:
            return working_chapter
    raise ValueError(
        f"Chapter {chapter_number} remained incomplete after targeted topic repair: "
        + "; ".join(errors)
    )


def _repair_final_project(
    model_name: str,
    project: object,
    errors: list[str],
    context: str,
    api_key: str,
    read_timeout: int,
    max_retries: int,
    backoff_seconds: float,
) -> dict:
    repair_prompt = f"""Repair only the final project object for this course. Do not regenerate the course or its chapters.
Return JSON with exactly one top-level key, "final_project", containing requirements, implementation_steps, complete_code, and sample_output.
Validation issues:
{json.dumps(errors, ensure_ascii=False)}
Course context:
{context}
Existing final project:
{json.dumps(project, ensure_ascii=False)}
Return only valid JSON."""
    for _ in range(_CHAPTER_REPAIR_ATTEMPTS):
        repaired = _request_model_json(
            model_name,
            [{"role": "user", "parts": [{"text": repair_prompt}]}],
            api_key,
            read_timeout,
            max_retries,
            backoff_seconds,
        )
        replacement = repaired.get("final_project")
        repaired_errors = _project_errors(replacement)
        if not repaired_errors and isinstance(replacement, dict):
            return replacement
        repair_prompt = f"""Repair only this course's final project. Do not regenerate chapters or the full course. Return JSON with exactly one top-level key, "final_project", containing requirements, implementation_steps, complete_code, and sample_output.
Validation issues still present:
{json.dumps(repaired_errors, ensure_ascii=False)}
Course context:
{context}
Existing final project:
{json.dumps(replacement if replacement is not None else project, ensure_ascii=False)}
Return only valid JSON."""
        project = replacement if replacement is not None else project
        errors = repaired_errors
    raise ValueError(
        "The final project remained incomplete after targeted repair: "
        + "; ".join(errors)
    )


def generate_course_outline(
    course_type: str,
    program: str | None,
    skill_track: str | None,
    title: str,
    academic_year: str | None,
    semester: str | None,
    description: str,
    level: str,
    duration: str,
    syllabus: str,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "AI Course Creator is unavailable because LEARNAI_GEMINI_API_KEY is not configured."
        )
    read_timeout = _read_integer_setting(
        "LEARNAI_GEMINI_READ_TIMEOUT", 25, 10, 300
    )
    max_retries = _read_integer_setting(
        "LEARNAI_GEMINI_MAX_RETRIES", 1, 0, 2
    )
    backoff_seconds = _read_float_setting(
        "LEARNAI_GEMINI_BACKOFF_SECONDS", 0.5, 0.0, 10.0
    )
    batch_size = _read_integer_setting(
        "LEARNAI_GEMINI_BATCH_SIZE", _COURSE_BATCH_SIZE, 1, 4
    )
    batch_workers = _read_integer_setting(
        "LEARNAI_GEMINI_BATCH_WORKERS", _COURSE_BATCH_WORKERS, 1, 4
    )
    context = (
        f"Course type: {course_type}\n"
        f"Academic program: {program or 'Not applicable'}\n"
        f"Skill track: {skill_track or 'Not applicable'}\n"
        f"Course: {title}\n"
        f"Academic session: {academic_year or 'Not applicable'}\n"
        f"Semester: {semester or 'Not applicable'}\n"
        f"Description: {description}\n"
        f"Level: {level}\n"
        f"Duration: {duration}"
    )

    def report_progress(message: str, completed: int, total: int) -> None:
        if progress_callback:
            progress_callback(message, completed, total)

    plan_prompt = f"""Plan a detailed, subject-specific course, but do not write lesson notes, quizzes, exercises, or code yet. Respond with valid JSON only.
Return overview, description, learning_objectives, and chapters. Each chapter must have title, description, learning_objectives, and 3 to 5 topic-plan objects with title, description, and learning_objectives.
Preserve supplied syllabus module names and their order. For Python Programming Fundamentals without supplied headings, plan exactly 8 chapters. The plan must be sufficient to expand each topic into accurate subject-specific teaching content.
Course context:
{context}
Syllabus text:
{syllabus[:30000]}
Return JSON in this shape:
{{"overview":"...","description":"...","learning_objectives":["..."],"chapters":[{{"title":"...","description":"...","learning_objectives":"...","topics":[{{"title":"...","description":"...","learning_objectives":"..."}}]}}]}}"""

    errors = []
    for model_name in _COURSE_GENERATION_MODELS:
        try:
            plan = _request_model_json(
                model_name,
                [{"role": "user", "parts": [{"text": plan_prompt}]}],
                api_key,
                read_timeout,
                max_retries,
                backoff_seconds,
            )
            planned_chapters = plan.get("chapters")
            if not isinstance(planned_chapters, list) or not planned_chapters:
                raise ValueError("The response contained no usable chapter plan.")
            expected_count = _expected_chapter_count(skill_track, title)
            if expected_count is not None and len(planned_chapters) != expected_count:
                raise ValueError(
                    "Python Programming Fundamentals requires exactly eight planned chapters."
                )
            for number, chapter in enumerate(planned_chapters, start=1):
                if (
                    not isinstance(chapter, dict)
                    or not str(chapter.get("title", "")).strip()
                    or not isinstance(chapter.get("topics"), list)
                    or not 3 <= len(chapter["topics"]) <= 5
                ):
                    raise ValueError(
                        f"Planned chapter {number} needs a title and 3 to 5 topics."
                    )

            outline = {
                "overview": plan.get("overview", ""),
                "description": plan.get("description", description),
                "learning_objectives": plan.get("learning_objectives", []),
                "title": title,
                "chapters": [None] * len(planned_chapters),
            }
            batch_ranges = [
                (start, min(start + batch_size, len(planned_chapters)))
                for start in range(0, len(planned_chapters), batch_size)
            ]
            total_steps = len(batch_ranges) + len(planned_chapters)
            report_progress("Course plan ready; generating chapter batches", 0, total_steps)
            batch_results = {}

            def generate_batch(start: int, stop: int, selected_model: str):
                selected_chapters = planned_chapters[start:stop]
                include_project = stop == len(planned_chapters)
                batch_prompt = f"""Generate detailed learning material only for the planned chapters below. Return JSON with a "chapters" array in the same order. Do not generate any other chapter.
For every chapter, retain its planned title and cover each planned topic accurately. Each chapter must have 3-5 topics, at least 5 valid four-option MCQs total, and at least 3 practical exercises total.
Every MCQ needs a correct answer and explanatory rationale; never fabricate filler questions. Notes need a clear explanation, practical example, expected output/result, and real-world application. Coding topics need working code examples and expected outputs in fenced code blocks. Each exercise needs title, task, difficulty, expected_output, and optional hint.
For the last batch, also return "final_project" with requirements, implementation_steps, complete_code, and sample_output. For code tracks provide complete working code. Python Programming Fundamentals needs a Student Marks Management System.
Course context:
{context}
Planned chapters:
{json.dumps(selected_chapters, ensure_ascii=False)}
Include final_project: {str(include_project).lower()}
Each topic object inside a chapter must use EXACTLY these keys and no others are required:
- "title": string
- "notes": string of SUBSTANTIAL teaching notes — at least 300 words covering the concept, syntax rules, semantics, common mistakes, and at least two fenced code blocks (```) each followed by its expected output. The notes text must literally include an "Example" section, an "Expected output" or "Expected result" line, and a "Real-world" or "practical application" sentence.
- "examples": string containing one complete practical program for the topic: the full runnable source code in a fenced block, the exact expected output, and a paragraph explaining how the program works.
- "quiz_questions": array of EXACTLY 10 objects, each with "prompt" (string), "options" (array of exactly 4 objects having keys "id" with values "A" through "D" and "text"), "correct_answer" (one of "A"-"D"), "explanation" (string), and "marks" (integer 1). The 10 questions must carry exactly 10 marks total.
- "exercises": array of objects, each with "title", "task", "difficulty" ("Easy", "Medium", or "Hard"), "expected_output", and optional "hint".
- "quiz_passing_pct": integer 80 and "quiz_time_limit_minutes": integer 15.
Put quiz questions and exercises INSIDE each topic object. Do NOT place "mcqs" or "exercises" arrays at the chapter level, and do NOT use a "content" key for notes — use "notes".
Return only valid JSON."""
                return _request_model_json(
                    selected_model,
                    [{"role": "user", "parts": [{"text": batch_prompt}]}],
                    api_key,
                    read_timeout,
                    max_retries,
                    backoff_seconds,
                    retry_read_timeout=False,
                )

            def request_batch_with_fallback(
                start: int,
                stop: int,
                failed_model: str,
            ) -> dict:
                batch_errors = []
                model_order = [
                    candidate for candidate in _COURSE_GENERATION_MODELS
                    if candidate != failed_model
                ]
                for candidate_model in model_order:
                    try:
                        batch = generate_batch(start, stop, candidate_model)
                        generated_chapters = batch.get("chapters")
                        if (
                            not isinstance(generated_chapters, list)
                            or len(generated_chapters) != stop - start
                        ):
                            raise ValueError("the response omitted planned chapters")
                        return batch
                    except (requests.RequestException, KeyError, TypeError, ValueError) as error:
                        batch_errors.append(
                            f"{candidate_model}: {type(error).__name__}"
                        )
                raise RuntimeError(
                    f"Chapter batch {start + 1}-{stop} failed on configured models "
                    f"({'; '.join(batch_errors)})."
                )

            with ThreadPoolExecutor(
                max_workers=min(batch_workers, len(batch_ranges))
            ) as executor:
                futures = {}
                for start, stop in batch_ranges:
                    report_progress(
                        f"Generating chapters {start + 1}-{stop}",
                        len(batch_results),
                        total_steps,
                    )
                    futures[
                        executor.submit(generate_batch, start, stop, model_name)
                    ] = (start, stop)
                for future in as_completed(futures):
                    start, stop = futures[future]
                    try:
                        batch = future.result()
                        generated_chapters = batch.get("chapters")
                        if (
                            not isinstance(generated_chapters, list)
                            or len(generated_chapters) != stop - start
                        ):
                            raise ValueError("the response omitted planned chapters")
                    except (requests.RequestException, KeyError, TypeError, ValueError):
                        batch = request_batch_with_fallback(
                            start, stop, model_name
                        )
                    batch_results[start] = batch
                    report_progress(
                        f"Generated chapters {start + 1}-{stop}",
                        len(batch_results),
                        total_steps,
                    )

            for start, stop in batch_ranges:
                batch = batch_results[start]
                for offset, chapter in enumerate(batch["chapters"]):
                    number = start + offset + 1
                    chapter_errors = _chapter_errors(chapter, number, skill_track)
                    if chapter_errors:
                        report_progress(
                            f"Repairing invalid topics or quiz items in chapter {number}",
                            len(batch_results) + number - 1,
                            total_steps,
                        )
                        repair_errors = []
                        for candidate_model in _COURSE_GENERATION_MODELS:
                            try:
                                chapter = _repair_chapter(
                                    candidate_model,
                                    chapter,
                                    number,
                                    chapter_errors,
                                    context,
                                    skill_track,
                                    api_key,
                                    read_timeout,
                                    max_retries,
                                    backoff_seconds,
                                )
                                break
                            except (requests.RequestException, KeyError, TypeError, ValueError) as error:
                                repair_errors.append(
                                    f"{candidate_model}: {type(error).__name__}"
                                )
                        else:
                            raise RuntimeError(
                                f"Chapter {number} could not be repaired without "
                                f"regenerating valid chapters ({'; '.join(repair_errors)})."
                            )
                    outline["chapters"][number - 1] = chapter

            final_project = batch_results[batch_ranges[-1][0]].get("final_project")
            if _project_errors(final_project):
                report_progress(
                    "Repairing the final project",
                    total_steps - 1,
                    total_steps,
                )
                project_errors = []
                for candidate_model in _COURSE_GENERATION_MODELS:
                    try:
                        final_project = _repair_final_project(
                            candidate_model,
                            final_project,
                            _project_errors(final_project),
                            context,
                            api_key,
                            read_timeout,
                            max_retries,
                            backoff_seconds,
                        )
                        break
                    except (requests.RequestException, KeyError, TypeError, ValueError) as error:
                        project_errors.append(
                            f"{candidate_model}: {type(error).__name__}"
                        )
                else:
                    raise RuntimeError(
                        "The final project could not be completed "
                        f"({'; '.join(project_errors)})."
                    )
            outline["final_project"] = final_project
            report_progress("Validating complete course", total_steps, total_steps)
            return validate_course_outline(outline, skill_track, title)
        except requests.Timeout:
            errors.append(f"{model_name}: timed out")
        except requests.HTTPError as error:
            status = getattr(error.response, "status_code", None)
            errors.append(
                f"{model_name}: temporary service error (HTTP {status})"
                if status in _TRANSIENT_HTTP_STATUS_CODES
                else f"{model_name}: request rejected (HTTP {status or 'unknown'})"
            )
        except requests.RequestException as error:
            errors.append(f"{model_name}: network request failed ({type(error).__name__})")
        except (KeyError, IndexError, TypeError, ValueError) as error:
            errors.append(f"{model_name}: incomplete or invalid course content ({error})")
    raise RuntimeError(
        "LearnAI could not generate a complete course. No draft was saved. "
        "Gemini model results: "
        + "; ".join(errors)
        + ". Please try again later or contact your administrator if the problem persists."
    )
