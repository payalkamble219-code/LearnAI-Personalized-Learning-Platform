import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.session_roles import clear_other_role_sessions

apply_custom_theme(); render_sidebar_header()
if not st.session_state.get("teacher_logged_in") or not st.session_state.get("teacher_user"):
    st.error("Please sign in to the Teacher Portal."); st.stop()
teacher = st.session_state["teacher_user"]
st.markdown("### 👤 My Profile")
st.markdown(f"**Name:** {teacher.get('name')}  \n**Email:** {teacher.get('email')}  \n**Department:** {teacher.get('department') or '—'}")
if st.button("Sign Out"):
    st.session_state["_auth_bridge_clear"] = True
    clear_other_role_sessions(st.session_state, None)
    st.rerun()
