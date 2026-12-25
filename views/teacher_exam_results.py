import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

apply_custom_theme(); render_sidebar_header()
if not st.session_state.get("teacher_logged_in") or not st.session_state.get("teacher_user"):
    st.error("Please sign in to the Teacher Portal."); st.stop()
teacher_id = st.session_state["teacher_user"]["id"]
st.markdown("### 📋 Exam Evaluation & Results")
try:
    submissions = db.get_teacher_exam_submissions(teacher_id)
except (sqlite3.Error, AttributeError) as exc:
    st.error(f"Could not load exam submissions: {exc}"); st.stop()
if not submissions:
    st.info("No Final Exam submissions are available for your papers.")
else:
    for row in submissions[:100]:
        st.markdown(
            f"**{row['student_name']}** — {row['course_title']} / {row['paper_title']} "
            f"(attempt {row['attempt_no']})"
        )
        st.caption(
            f"{row['total_awarded']}/{row['total_max']} · {row['percentage']}% · "
            f"{row['status']} · {row['result'] or 'pending approval'}"
        )
    st.info("Open **Final Exam Management** to inspect answer-level AI suggestions and approve results.")
