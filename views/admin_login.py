import time

import streamlit as st

import database.data as db
from utils.config import get_config_value
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.session_roles import clear_other_role_sessions


st.set_page_config(
    page_title="LearnAI Admin Sign In",
    page_icon="🛡️",
    layout="wide",
)
apply_custom_theme()
render_sidebar_header()

st.markdown("""
<div class="hero-container">
    <h2>Administrator Sign In</h2>
    <p>Use the single administrator account configured by the LearnAI operator.</p>
</div>
""", unsafe_allow_html=True)

if db.is_admin_session_valid(st.session_state.get("admin_session")):
    st.success("An administrator session is already active.")
    if st.button("Sign out of Admin Portal", type="primary"):
        st.session_state["_auth_bridge_clear"] = True
        st.session_state.pop("auth_token", None)
        db.logout_admin(st.session_state)
        st.rerun()
else:
    missing_configuration = [
        setting
        for setting in ("LEARNAI_ADMIN_EMAIL", "LEARNAI_ADMIN_PASSWORD_HASH")
        if not get_config_value(setting).strip()
    ]
    if missing_configuration:
        st.error(
            "Admin sign-in is disabled until the operator configures "
            + ", ".join(missing_configuration)
            + " in the environment or Streamlit secrets."
        )
    else:
        now = time.time()
        locked_until = st.session_state.get("admin_login_locked_until", 0.0)
        if now >= locked_until:
            st.session_state.pop("admin_login_locked_until", None)
            st.session_state.pop("admin_login_failures", None)
        else:
            st.warning(
                f"Too many failed attempts. Try again in "
                f"{max(1, int(locked_until - now))} seconds."
            )
        with st.form("admin_sign_in_form", clear_on_submit=True):
            email = st.text_input("Administrator email")
            password = st.text_input(
                "Administrator password",
                type="password",
            )
            submitted = st.form_submit_button(
                "Sign in to Admin Portal",
                use_container_width=True,
                type="primary",
                disabled=now < locked_until,
            )

        if submitted:
            admin_session = db.authenticate_admin(email, password)
            if admin_session is None:
                failures = st.session_state.get("admin_login_failures", 0) + 1
                if failures >= 5:
                    st.session_state["admin_login_failures"] = 0
                    st.session_state["admin_login_locked_until"] = time.time() + 300
                    st.error("Too many failed attempts. Admin sign-in is locked for five minutes.")
                else:
                    st.session_state["admin_login_failures"] = failures
                    st.error("The administrator credentials could not be verified.")
            else:
                st.session_state.pop("admin_login_failures", None)
                st.session_state.pop("admin_login_locked_until", None)
                clear_other_role_sessions(st.session_state, "admin")
                st.session_state["admin_session"] = admin_session
                st.session_state["admin_last_activity"] = admin_session["issued_at"]
                from utils.session_token import issue_portal_token
                st.session_state["auth_token"] = issue_portal_token(
                    "admin", sess=admin_session)
                st.success("Administrator sign-in successful.")
                st.rerun()

st.caption(
    "Admin credentials are operator-configured and cannot be created through "
    "student or teacher registration."
)
