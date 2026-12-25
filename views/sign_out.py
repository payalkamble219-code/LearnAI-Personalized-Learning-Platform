import streamlit as st
from utils.session_roles import clear_all_portal_sessions

st.set_page_config(page_title="LearnAI – Sign Out", page_icon="🚪")
st.session_state["_auth_bridge_clear"] = True
clear_all_portal_sessions(st.session_state)
st.success("You have been signed out of LearnAI.")
if st.button("Return to Home"):
    st.rerun()
