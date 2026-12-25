import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.portal_guards import require_parent_id
from utils.session_roles import clear_other_role_sessions

apply_custom_theme(); render_sidebar_header()
require_parent_id()
parent = st.session_state["parent_user"]
child = st.session_state.get("parent_student") or {}
st.markdown("### 👤 My Profile")
st.markdown(f"**Name:** {parent.get('name') or parent.get('parent_name')}  \n**Email:** {parent.get('email') or parent.get('parent_email')}  \n**Phone:** {parent.get('phone') or '—'}")
if child:
    st.markdown(f"**Linked child:** {child.get('name') or '—'} ({child.get('email') or '—'})")
if st.button("Sign Out"):
    st.session_state["_auth_bridge_clear"] = True
    clear_other_role_sessions(st.session_state, None)
    st.rerun()
