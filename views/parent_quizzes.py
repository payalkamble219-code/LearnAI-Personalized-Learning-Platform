import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db
from utils.portal_guards import require_linked_student_id

apply_custom_theme(); render_sidebar_header()
_parent_id, student_id = require_linked_student_id()
st.markdown("### 📝 Quiz & Assessment Results")
try:
    rows = db.get_student_assessments(student_id)
except sqlite3.Error as exc:
    st.error(f"Could not load assessments: {exc}"); st.stop()
if not rows:
    st.info("No quiz or assessment results yet.")
else:
    st.dataframe(rows, use_container_width=True, hide_index=True)
