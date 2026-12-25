import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

apply_custom_theme(); render_sidebar_header()
if not st.session_state.get("teacher_logged_in") or not st.session_state.get("teacher_user"):
    st.error("Please sign in to the Teacher Portal."); st.stop()
teacher_id = st.session_state["teacher_user"]["id"]
st.markdown("### 🔔 Notifications")
items = db.get_teacher_notifications(teacher_id, limit=100)
if st.button("Mark all read"):
    db.mark_all_teacher_notifications_read(teacher_id); st.rerun()
if not items:
    st.info("No notifications yet.")
else:
    for item in items:
        prefix = "" if item.get("is_read") else "🔵 "
        st.markdown(f"{prefix}**{item.get('title')}** — {item.get('created_at')}")
        st.caption(item.get("message") or item.get("type"))
        if not item.get("is_read") and st.button("Mark read", key=f"tn_{item['id']}"):
            db.mark_teacher_notification_read(item["id"], teacher_id); st.rerun()
