import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db
from utils.portal_guards import require_linked_student_id

apply_custom_theme(); render_sidebar_header()
_parent_id, student_id = require_linked_student_id()
st.markdown("### 🏆 Final Exam Results")
try:
    rows = db.get_parent_final_exam_results(student_id)
except (sqlite3.Error, AttributeError) as exc:
    st.error(f"Could not load exam results: {exc}"); st.stop()
if not rows:
    st.info("No teacher-approved Final Exam results yet.")
else:
    for row in rows:
        st.markdown(f"**{row['course_title']} — {row['paper_title']}**")
        st.caption(f"Attempt {row['attempt_no']}: {row['total_awarded']}/{row['total_max']} ({row['percentage']}%) · {row['result']} · approved {row['approved_at']}")
