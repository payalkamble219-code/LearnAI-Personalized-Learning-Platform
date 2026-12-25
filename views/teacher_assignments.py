import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

apply_custom_theme(); render_sidebar_header()
if not st.session_state.get("teacher_logged_in") or not st.session_state.get("teacher_user"):
    st.error("Please sign in to the Teacher Portal."); st.stop()
teacher_id = st.session_state["teacher_user"]["id"]
st.markdown("### 📝 Assignments & Practice Papers")
try:
    assignments = db.get_all_assignments(teacher_id)
except (sqlite3.Error, AttributeError) as exc:
    st.error(f"Could not load assignments: {exc}"); st.stop()
if not assignments:
    st.info("No assignments have been created yet. Use the full Teacher Portal to author new assignments.")
else:
    for item in assignments:
        st.markdown(f"**{item.get('title')}** — due {item.get('due_date')}")
        st.caption(f"Course: {item.get('course_title') or item.get('course_id')} · Status: {item.get('status')}")
