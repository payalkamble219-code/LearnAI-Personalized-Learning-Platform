"""Streamlit wrapper for the exam proctoring browser component.

The component requests camera/microphone permission (explicit browser consent),
detects tab switches / window focus loss, and reports session signals back to
Python via the Streamlit component protocol. Signals are stored for teacher
review only — they never automatically penalize a student.
"""
import streamlit.components.v1 as components

_exam_proctor = components.declare_component(
    "exam_proctor",
    path="static/exam_proctor",
)


def exam_proctor_component(key: str):
    """Render the monitoring widget; returns the latest event-log payload.

    The component sends a JSON string ``{"events": [...]}`` (or the raw list,
    depending on protocol version). Returns a list of event dicts or [].
    """
    import json

    value = _exam_proctor(key=key, default=None)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        parsed = value
        # Unwrap repeated JSON string encoding (component protocol may
        # serialize the payload more than once).
        for _ in range(3):
            if not isinstance(parsed, str):
                break
            try:
                parsed = json.loads(parsed)
            except ValueError:
                return []
        events = parsed.get("events") if isinstance(parsed, dict) else parsed
        return events if isinstance(events, list) else []
    if isinstance(value, dict):
        events = value.get("events")
        return events if isinstance(events, list) else []
    return []
