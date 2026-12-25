"""Cached translation of stored remedial lesson display content."""

import copy
import hashlib
import json
import re
from functools import lru_cache

from utils.ai_provider import call_gemini
from utils.config import get_config_value

_NON_TRANSLATABLE_KEYS = {
    "id",
    "source",
    "source_question_id",
    "answer_id",
    "url",
    "type",
    "language",
    "status",
    "attempted_at",
}
_TRANSLATION_VERSION = "remedial-display-v1"
_PROTECTED_RE = re.compile(
    r"```[\s\S]*?```|(?<!`)`[^`\n]+`(?!`)|https?://[^\s)<>\]]+"
)


def _collect_text(value, path=(), parent_key=""):
    fields = []
    if isinstance(value, dict):
        code_option = (
            "id" in value
            and isinstance(value.get("text"), str)
            and (
                "\n" in value["text"]
                or re.match(
                    r"\s*(?:#|from\s+\w+|import\s+\w+|def\s+\w+|class\s+\w+|"
                    r"return\b|print\s*\(|[A-Za-z_]\w*\s*=)",
                    value["text"],
                )
            )
        )
        for key, child in value.items():
            if (
                key in _NON_TRANSLATABLE_KEYS
                or (key == "correct_answer" and "options" in value)
                or (key == "text" and code_option)
            ):
                continue
            fields.extend(_collect_text(child, path + (key,), key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            fields.extend(_collect_text(child, path + (index,), parent_key))
    elif isinstance(value, str) and value.strip():
        fields.append((path, value))
    return fields


def _protect(text):
    protected = []
    def replace(match):
        token = f"LEARNAI_LOCKED_{len(protected):04d}_VALUE"
        protected.append((token, match.group(0)))
        return token

    return _PROTECTED_RE.sub(replace, text), protected


def _extract_json_array(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end < start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, list) else None


@lru_cache(maxsize=256)
def _translate_cached(lesson_id, language, content_version, source_values_json):
    if not lesson_id or not content_version:
        return None, "lesson translation cache identity is incomplete"
    api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
    if not api_key:
        return None, "translation service is not configured"

    source_values = json.loads(source_values_json)
    protected_values = []
    protected_strings = []
    for source in source_values:
        protected_text, tokens = _protect(source)
        protected_strings.append(protected_text)
        protected_values.append(tokens)

    try:
        response, error = call_gemini(
            api_key=api_key,
            system_prompt=(
                f"Translate every human-readable string into {language}. "
                "Keep the input list order and length exactly. Preserve all "
                "LEARN in-code placeholders verbatim, all Markdown formatting, "
                "URLs, code, identifiers, programming keywords, numbers, and "
                "technical names exactly. Return only a valid JSON array of "
                "strings, with no prose or Markdown fence."
            ),
            contents=[{
                "role": "user",
                "parts": [{"text": json.dumps(protected_strings, ensure_ascii=False)}],
            }],
        )
    except Exception as exc:
        return None, f"translation request failed ({type(exc).__name__})"
    if error or not response:
        return None, f"translation service returned {error or 'no result'}"

    translated = _extract_json_array(response)
    if (translated is None or len(translated) != len(source_values)
            or any(not isinstance(item, str) for item in translated)):
        return None, "translation service returned an invalid result"

    restored = []
    for text, tokens in zip(translated, protected_values):
        for token, original in tokens:
            if text.count(token) != 1:
                return None, "translation did not preserve protected code or URLs"
            text = text.replace(token, original, 1)
        restored.append(text)
    return json.dumps(restored, ensure_ascii=False), None


def translate_remedial_content(lesson_id, content, language):
    """Translate display strings without changing identifiers or stored content.

    Returns a deep-copied translated value and an error string. On failure,
    the copy remains in its source language so the caller can show a warning.
    """
    original = copy.deepcopy(content)
    if language == "English":
        return original, None

    fields = _collect_text(original)
    if not fields:
        return original, None
    content_json = json.dumps(original, ensure_ascii=False, sort_keys=True)
    version = hashlib.sha256(
        f"{_TRANSLATION_VERSION}:{content_json}".encode("utf-8")
    ).hexdigest()
    source_values = [value for _, value in fields]
    source_values_json = json.dumps(source_values, ensure_ascii=False)
    translated_json, error = _translate_cached(
        str(lesson_id), language, version, source_values_json
    )
    if error:
        return original, error

    translated_values = json.loads(translated_json)
    translated = original
    for (path, _), value in zip(fields, translated_values):
        parent = translated
        for part in path[:-1]:
            parent = parent[part]
        parent[path[-1]] = value
    return translated, None


def clear_translation_cache():
    """Clear cached translations (primarily for tests and explicit refreshes)."""
    _translate_cached.cache_clear()
