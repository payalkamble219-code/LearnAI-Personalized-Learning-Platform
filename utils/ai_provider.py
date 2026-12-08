import logging

import requests


logger = logging.getLogger(__name__)

GEMINI_MODELS = (
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
)


def call_gemini(
    api_key: str,
    system_prompt: str,
    contents: list[dict],
) -> tuple[str | None, str | None]:
    """Return user-facing Gemini text and a non-sensitive failure category."""
    failures: list[str] = []
    active_key = api_key.strip()
    if not active_key:
        return None, "configuration"

    for model_name in GEMINI_MODELS:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent"
        )
        try:
            response = requests.post(
                url,
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": contents,
                },
                headers={"x-goog-api-key": active_key},
                timeout=(5, 30),
            )
        except requests.RequestException as error:
            logger.warning(
                "Gemini request failed (model=%s, error_type=%s)",
                model_name,
                type(error).__name__,
            )
            failures.append("network")
            continue

        if response.status_code != 200:
            category = (
                "quota" if response.status_code == 429
                else "network" if response.status_code >= 500
                else "provider"
            )
            logger.warning(
                "Gemini returned HTTP error (model=%s, status=%s, category=%s)",
                model_name,
                response.status_code,
                category,
            )
            failures.append(category)
            if response.status_code not in (404, 429, 503) and response.status_code < 500:
                break
            continue

        try:
            data = response.json()
        except ValueError:
            logger.warning("Gemini returned invalid JSON (model=%s)", model_name)
            failures.append("malformed")
            continue

        if not isinstance(data, dict):
            logger.warning("Gemini returned a non-object response (model=%s)", model_name)
            failures.append("malformed")
            continue

        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            logger.warning("Gemini response had no candidates (model=%s)", model_name)
            failures.append("empty")
            continue

        candidate = candidates[0]
        content = candidate.get("content") if isinstance(candidate, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            logger.warning("Gemini candidate had malformed content (model=%s)", model_name)
            failures.append("malformed")
            continue

        response_text = "".join(
            part["text"]
            for part in parts
            if isinstance(part, dict)
            and isinstance(part.get("text"), str)
            and part["text"].strip()
            and not part.get("thought")
        ).strip()
        if response_text:
            return response_text, None

        logger.warning(
            "Gemini returned no user-facing text (model=%s, finish_reason=%s)",
            model_name,
            candidate.get("finishReason", "unknown")
            if isinstance(candidate, dict) else "unknown",
        )
        failures.append("empty")

    for category in ("quota", "network", "malformed", "empty", "provider"):
        if category in failures:
            return None, category
    return None, "provider"


# -------------------------------------------------------------
# Phase 4: audio input (speech) and TTS output helpers.
# These are additive — call_gemini above is unchanged.
# -------------------------------------------------------------

AUDIO_UNDERSTANDING_MODELS = (
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
)

TTS_MODELS = (
    "gemini-3.8-flash-tts",
    "gemini-3.8-flash-lite-tts",
)

# ~25 seconds of 16 kHz opus/webm audio is far below Gemini's 20 MB inline limit.
MAX_AUDIO_BYTES = 2 * 1024 * 1024  # 2 MB hard cap


def _post_gemini(model_name: str, api_key: str, payload: dict) -> tuple[dict | None, str | None, bool]:
    """POST a raw generateContent payload.

    Returns (json_data, error_category, fatal). ``fatal`` is True for
    non-retryable HTTP errors (400/403/404) so callers can stop the
    model fallback loop immediately; quota/network/5xx/malformed stay
    retryable across fallback models.
    """
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent"
    )
    try:
        response = requests.post(
            url,
            json=payload,
            headers={"x-goog-api-key": api_key.strip()},
            timeout=(5, 45),
        )
    except requests.RequestException as error:
        logger.warning(
            "Gemini audio request failed (model=%s, error_type=%s)",
            model_name, type(error).__name__,
        )
        return None, "network", False

    if response.status_code != 200:
        category = (
            "quota" if response.status_code == 429
            else "network" if response.status_code >= 500
            else "provider"
        )
        fatal = response.status_code in (400, 403, 404)
        logger.warning(
            "Gemini audio HTTP error (model=%s, status=%s, category=%s, fatal=%s)",
            model_name, response.status_code, category, fatal,
        )
        return None, category, fatal

    try:
        data = response.json()
    except ValueError:
        logger.warning("Gemini audio returned invalid JSON (model=%s)", model_name)
        return None, "malformed", False
    if not isinstance(data, dict):
        return None, "malformed", False
    return data, None, False


def _extract_candidate_parts(data: dict) -> list | None:
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return None
    candidate = candidates[0]
    content = candidate.get("content") if isinstance(candidate, dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    return parts if isinstance(parts, list) else None


def call_gemini_audio(
    api_key: str,
    system_prompt: str,
    audio_bytes: bytes,
    mime_type: str,
    text_prompt: str,
) -> tuple[str | None, str | None]:
    """Send inline audio + a text instruction; return (transcript_or_answer, error).

    The model both transcribes the audio and answers text_prompt in one call.
    """
    if not api_key or not api_key.strip():
        return None, "configuration"
    if not audio_bytes:
        return None, "empty_audio"
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        return None, "too_large"
    if not mime_type or not mime_type.startswith("audio/"):
        mime_type = "audio/webm"

    import base64

    failures: list[str] = []
    for model_name in AUDIO_UNDERSTANDING_MODELS:
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{
                "role": "user",
                "parts": [
                    {"text": text_prompt},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(audio_bytes).decode("ascii"),
                        }
                    },
                ],
            }],
        }
        data, error, fatal = _post_gemini(model_name, api_key, payload)
        if error:
            failures.append(error)
            if fatal:
                break
            continue
        parts = _extract_candidate_parts(data)
        if not parts:
            failures.append("empty")
            continue
        text = "".join(
            part["text"]
            for part in parts
            if isinstance(part, dict)
            and isinstance(part.get("text"), str)
            and part["text"].strip()
            and not part.get("thought")
        ).strip()
        if text:
            return text, None
        failures.append("empty")

    for category in ("quota", "network", "malformed", "empty", "provider", "too_large"):
        if category in failures:
            return None, category
    return None, "provider"


def call_gemini_tts(
    api_key: str,
    text: str,
    voice: str = "Kore",
) -> tuple[bytes | None, str | None]:
    """Convert text to speech via Gemini TTS. Returns (wav_bytes, error).

    Only called on explicit user request. Verifies the response actually
    contains playable audio before returning bytes.
    """
    if not api_key or not api_key.strip():
        return None, "configuration"
    if not text or not text.strip():
        return None, "empty"
    text = text.strip()[:4000]  # cap TTS input length

    import base64

    failures: list[str] = []
    for model_name in TTS_MODELS:
        payload = {
            "contents": [{
                "role": "user",
                "parts": [{"text": text}],
            }],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice}
                    }
                },
            },
        }
        data, error, fatal = _post_gemini(model_name, api_key, payload)
        if error:
            failures.append(error)
            if fatal:
                break
            continue
        parts = _extract_candidate_parts(data)
        if not parts:
            failures.append("empty")
            continue
        audio_bytes = None
        for part in parts:
            if not isinstance(part, dict):
                continue
            inline = part.get("inline_data") or part.get("inlineData")
            if isinstance(inline, dict):
                b64 = inline.get("data")
                if isinstance(b64, str) and b64:
                    try:
                        audio_bytes = base64.b64decode(b64)
                    except ValueError:
                        audio_bytes = None
                    if audio_bytes:
                        break
        if audio_bytes and audio_bytes[:4] == b"RIFF":
            return audio_bytes, None
        failures.append("malformed" if audio_bytes else "empty")

    for category in ("quota", "network", "malformed", "empty", "provider"):
        if category in failures:
            return None, category
    return None, "provider"
