import sqlite3
import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

apply_custom_theme(); render_sidebar_header()
if not st.session_state.get("teacher_logged_in") or not st.session_state.get("teacher_user"):
    st.error("Please sign in to the Teacher Portal."); st.stop()
teacher_id = st.session_state["teacher_user"]["id"]
st.markdown("### 🏆 Certificates Approval")
try:
    queue = db.get_teacher_certificate_queue(teacher_id)
except (sqlite3.Error, AttributeError) as exc:
    st.error(f"Could not load certificate queue: {exc}"); st.stop()
if not queue:
    st.info("No approved PASS results are waiting for certificate approval.")
else:
    for row in queue:
        st.markdown(f"**{row['student_name']}** — {row['course_title']}")
        st.caption(f"Exam: {row['total_awarded']}/{row['total_max']} ({row['percentage']}%) · Approved {row['approved_at']}")
        note = st.text_input("Approval note", key=f"cert_note_{row['exam_submission_id']}")
        if st.button("Approve & Issue Certificate", key=f"cert_ok_{row['exam_submission_id']}"):
            try:
                result = db.approve_certificate_for_course(
                    teacher_id, row["student_id"], row["course_id"], note)
                st.success(f"Certificate issued: {result.get('certificate_code')}")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
