import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db
from utils.portal_guards import require_linked_student_id

apply_custom_theme(); render_sidebar_header()
_parent_id, student_id = require_linked_student_id()
st.markdown("### 📈 Child Learning Progress")
try:
    enrollments = db.get_student_enrollments(student_id)
except sqlite3.Error as exc:
    st.error(f"Could not load progress: {exc}"); st.stop()
if not enrollments:
    st.info("No course enrollments yet.")
else:
    for item in enrollments:
        st.markdown(f"**{item.get('course_title') or item.get('title')}** — {item.get('progress_pct', 0)}%")
        st.caption(f"Completed modules: {item.get('completed_modules')}")
