import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to view Final Examinations.")
    st.stop()

student_id = st.session_state["user"]["id"]
st.markdown("### 📝 Final Examinations")
try:
    # Single call returns one overview row per enrolled published course,
    # already filtered by exam_course_eligible server-side.
    overview_rows = db.get_student_final_exam_overview(student_id)
    enrollments = {e.get("id"): e for e in db.get_student_enrollments(student_id)}
except sqlite3.Error as exc:
    st.error(f"Could not load examinations: {exc}")
    st.stop()

exam_rows = [
    (enrollments.get(item["course_id"]), item)
    for item in overview_rows
    if item.get("paper") or item.get("submission")
]
exam_rows = [(e, o) for e, o in exam_rows if e is not None]

if not exam_rows:
    st.info("No published Final Examinations are available for your enrolled courses yet.")
else:
    for enrollment, overview in exam_rows:
        course_id = overview["course_id"]
        course_title = (
            enrollment.get("course_title")
            or enrollment.get("title")
            or overview.get("course_title")
            or "Course"
        )
        paper = overview.get("paper") or {}
        submission = overview.get("submission") or {}
        if submission:
            status = submission.get("status") or "submitted"
        elif overview.get("eligible"):
            status = "available"
        else:
            status = "locked"
        st.markdown(
            f"**{enrollment.get('icon') or overview.get('icon') or '📝'} "
            f"{course_title} — {paper.get('title') or 'Final Examination'}**"
        )
        st.caption(
            f"Status: {status} · Marks: {paper.get('total_marks', 70)} · "
            f"Duration: {paper.get('duration_minutes', 180)} min"
        )
        if overview.get("eligible") and not submission:
            if st.button("Open Examination", key=f"open_exam_{course_id}"):
                st.session_state["selected_course_id"] = course_id
                st.session_state["course_tab"] = "Learn"
                st.switch_page("views/courses.py")
        elif submission:
            st.caption(
                f"Attempt {submission.get('attempt_no')}: {submission.get('status')} · "
                f"{submission.get('total_awarded')}/{submission.get('total_max')} · "
                f"{submission.get('result') or 'pending approval'}"
            )
