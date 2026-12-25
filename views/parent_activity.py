import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db
from utils.portal_guards import require_linked_student_id

apply_custom_theme(); render_sidebar_header()
_parent_id, student_id = require_linked_student_id()
st.markdown("### 🕒 Learning Activity")
try:
    enrollments = db.get_student_enrollments(student_id)
    assessments = db.get_student_assessments(student_id)
except Exception as exc:
    st.error(f"Could not load activity: {exc}"); st.stop()
st.metric("Enrolled courses", len(enrollments))
st.metric("Assessment attempts", len(assessments))
for item in enrollments[:10]:
    st.caption(f"{item.get('course_title') or item.get('title')}: last accessed {item.get('last_accessed') or '—'}")
