import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db
from utils.portal_guards import require_parent_id

apply_custom_theme(); render_sidebar_header()
parent_id = require_parent_id()
st.markdown("### 🔔 Notifications")
items = db.get_parent_notifications(parent_id, limit=100)
if st.button("Mark all read"):
    db.mark_all_parent_notifications_read(parent_id); st.rerun()
if not items:
    st.info("No notifications yet.")
else:
    for item in items:
        prefix = "" if item.get("is_read") else "🔵 "
        st.markdown(f"{prefix}**{item.get('title')}** — {item.get('created_at')}")
        st.caption(f"{item.get('student_name')}: {item.get('message')}")
        if not item.get("is_read") and st.button("Mark read", key=f"pn_{item['id']}"):
            db.mark_parent_notification_read(item["id"], parent_id); st.rerun()
