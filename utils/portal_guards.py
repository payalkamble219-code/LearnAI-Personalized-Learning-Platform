"""Shared server-side guards for role-isolated portal pages."""

import streamlit as st

import database.data as db
from utils.session_roles import clear_other_role_sessions


def require_student_id() -> int:
    if not st.session_state.get("logged_in") or not st.session_state.get("user"):
        st.error("Please sign in to continue.")
        st.stop()
    return int(st.session_state["user"]["id"])


def require_teacher_id() -> int:
    if not st.session_state.get("teacher_logged_in") or not st.session_state.get("teacher_user"):
        st.error("Please sign in to the Teacher Portal.")
        st.stop()
    return int(st.session_state["teacher_user"]["id"])


def require_parent_id() -> int:
    if not st.session_state.get("parent_logged_in") or not st.session_state.get("parent_user"):
        st.error("Please sign in to the Parent Portal.")
        st.stop()
    return int(st.session_state["parent_user"]["id"])


def require_linked_student_id() -> tuple[int, int]:
    """Return (parent_id, student_id) only for the authorized linked child."""
    parent_id = require_parent_id()
    student = st.session_state.get("parent_student") or {}
    student_id = student.get("id")
    if not student_id or not db.is_parent_authorized_for_student(parent_id, int(student_id)):
        for key in ("parent_logged_in", "parent_user", "parent_student"):
            st.session_state.pop(key, None)
        st.error("This guardian session is not authorized for that student.")
        st.stop()
    return parent_id, int(student_id)
