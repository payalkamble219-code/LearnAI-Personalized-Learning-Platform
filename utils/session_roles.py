"""Helpers for keeping Streamlit role sessions mutually exclusive."""

ROLE_SESSION_KEYS = {
    "student": ("logged_in", "user", "auth_token"),
    "teacher": ("teacher_logged_in", "teacher_user"),
    "parent": ("parent_logged_in", "parent_user", "parent_student"),
    "admin": ("admin_session", "admin_last_activity"),
}

ALL_PORTAL_KEYS = tuple(
    key for keys in ROLE_SESSION_KEYS.values() for key in keys
)


def clear_other_role_sessions(session_state, active_role: str | None) -> None:
    """Remove every portal session except ``active_role``.

    ``active_role=None`` clears all portal sessions. Widget state and
    non-auth keys are intentionally left untouched.
    """
    for role, keys in ROLE_SESSION_KEYS.items():
        if role == active_role:
            continue
        for key in keys:
            session_state.pop(key, None)


def clear_all_portal_sessions(session_state) -> None:
    """Sign out of every LearnAI portal at once."""
    clear_other_role_sessions(session_state, None)
    for key in (
        "teacher_section",
        "parent_section",
        "teacher_exam_section",
        "tn_panel_open",
        "pn_panel_open",
        "admin_section",
    ):
        session_state.pop(key, None)
