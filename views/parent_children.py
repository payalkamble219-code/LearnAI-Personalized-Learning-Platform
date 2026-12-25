import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.portal_guards import require_linked_student_id

apply_custom_theme(); render_sidebar_header()
_parent_id, student_id = require_linked_student_id()
child = st.session_state["parent_student"]
st.markdown("### 👨‍👩‍👧 Linked Children")
st.markdown(f"**{child.get('name')}** — {child.get('email')}")
st.caption("This parent account is linked to one student record. Additional children require separate guardian links.")
