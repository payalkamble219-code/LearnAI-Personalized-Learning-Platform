import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

apply_custom_theme(); render_sidebar_header()
if not st.session_state.get("teacher_logged_in") or not st.session_state.get("teacher_user"):
    st.error("Please sign in to the Teacher Portal."); st.stop()
teacher_id = st.session_state["teacher_user"]["id"]
st.markdown("### 📈 Student Progress & Analytics")
try:
    courses = db.get_teacher_courses(teacher_id)
except (sqlite3.Error, AttributeError) as exc:
    st.error(f"Could not load courses: {exc}"); st.stop()
if not courses:
    st.info("No courses are assigned to you yet.")
else:
    course = st.selectbox("Course", courses, format_func=lambda c: c.get("title", "Course"))
    try:
        report = db.get_teacher_course_progress(teacher_id, course["id"])
    except Exception as exc:
        st.error(f"Could not load progress report: {exc}"); st.stop()
    st.dataframe(report, use_container_width=True, hide_index=True)
