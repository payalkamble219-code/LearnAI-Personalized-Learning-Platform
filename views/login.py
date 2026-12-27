import hashlib
import hmac
import math
import re
import sqlite3
import time

import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from database.data import (
    get_connection,
    login_student,
    reset_password_by_email,
)
from utils.config import get_config_value
from utils.email_otp import generate_otp, send_otp_email
from utils.session_roles import clear_other_role_sessions

RESET_OTP_EXPIRY_SECONDS = 5 * 60
RESET_OTP_MAX_ATTEMPTS = 5
RESET_OTP_RESEND_COOLDOWN_SECONDS = 60

DEMO_STUDENT_EMAIL = get_config_value("LEARNAI_DEMO_STUDENT_EMAIL")
DEMO_STUDENT_PASSWORD = get_config_value("LEARNAI_DEMO_STUDENT_PASSWORD")

apply_custom_theme()
render_sidebar_header()

st.markdown('<div id="auth-layout-marker"></div>', unsafe_allow_html=True)
col_l, col_center, col_r = st.columns([1, 1.8, 1])

with col_center:
    st.markdown("""
    <div style="text-align: center; margin-bottom: 24px;">
        <div style="font-size: 42px; margin-bottom: 6px;">🔐</div>
        <h2 style="font-weight: 800; color: #0f172a; margin-bottom: 6px;">Welcome Back to LearnAI</h2>
        <p style="color: #475569; font-size: 0.95rem;">Enter your credentials to continue your personalized learning path.</p>
    </div>
    """, unsafe_allow_html=True)

    # Demo quick-access helper card
    with st.expander("⚡ Instant Demo Quick-Access (Click to view test credentials)", expanded=False):
        st.write("Use the demo account configured by the application operator.")
        st.caption("Demo credentials are supplied through environment variables or Streamlit secrets.")
        if st.button("🚀 Fast Login as Demo Student"):
            demo_user = (
                login_student(DEMO_STUDENT_EMAIL, DEMO_STUDENT_PASSWORD)
                if DEMO_STUDENT_EMAIL and DEMO_STUDENT_PASSWORD
                else None
            )
            if demo_user:
                clear_other_role_sessions(st.session_state, "student")
                st.session_state["logged_in"] = True
                st.session_state["user"] = demo_user
                from utils.session_token import issue_student_token
                st.session_state["auth_token"] = issue_student_token(
                    demo_user["id"])
                st.success("🎉 Logged in successfully! Loading dashboard...")
                st.rerun()
            elif not DEMO_STUDENT_EMAIL or not DEMO_STUDENT_PASSWORD:
                st.info("Demo Student Login is not configured.")

    st.markdown('<div class="learnai-card">', unsafe_allow_html=True)

    with st.form("login_form"):
        email = st.text_input("Email Address", placeholder="name@example.com")
        password = st.text_input("Password", type="password", placeholder="Enter your password")

        st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
        submit_btn = st.form_submit_button("Sign In to Dashboard", use_container_width=True)

    if submit_btn:
        email = email.strip()
        if not email or not password:
            st.error("⚠️ Please provide both email and password.")
        else:
            student = login_student(email, password)
            if student:
                clear_other_role_sessions(st.session_state, "student")
                st.session_state["logged_in"] = True
                st.session_state["user"] = student
                from utils.session_token import issue_student_token
                st.session_state["auth_token"] = issue_student_token(
                    student["id"])
                st.success(f"🎉 Welcome back, {student['name']}!")
                st.rerun()
            else:
                st.error("❌ Invalid email or password. Please verify and try again.")

    st.markdown('</div>', unsafe_allow_html=True)

    # Forgot Password Flow
    with st.expander("🔑 Forgot Your Password?", expanded=False):
        st.markdown("<p style='font-size: 0.88rem; color: #475569;'>Reset your account password using your registered email address.</p>", unsafe_allow_html=True)
        reset_email = st.text_input("Enter your registered email", key="fp_email_input", placeholder="student@example.com").strip().lower()

        def send_password_reset_code(email: str) -> None:
            existing_reset = st.session_state.get("pw_reset_state")
            now = time.time()
            if (
                existing_reset
                and existing_reset["email"] == email
                and now - existing_reset["last_sent_at"] < RESET_OTP_RESEND_COOLDOWN_SECONDS
            ):
                st.info("Please wait before requesting another reset code.")
                return

            st.session_state.pop("pw_reset_state", None)
            conn = None
            try:
                conn = get_connection()
                found = conn.execute(
                    "SELECT id FROM students WHERE email = ?",
                    (email,),
                ).fetchone()
            except sqlite3.Error:
                st.error("Unable to process the password reset request right now. Please try again.")
                return
            finally:
                if conn is not None:
                    conn.close()

            if not found:
                st.info(
                    "If this email is registered, a password reset code has been sent. "
                    "Please check your inbox and spam folder."
                )
                return

            otp = generate_otp()
            success, _, _ = send_otp_email(email, otp, purpose="password_reset")
            if not success:
                st.error("We couldn't send a reset code right now. Please try again later.")
                return

            sent_at = time.time()
            st.session_state["pw_reset_state"] = {
                "email": email,
                "otp_hash": hashlib.sha256(otp.encode("utf-8")).hexdigest(),
                "expires_at": sent_at + RESET_OTP_EXPIRY_SECONDS,
                "last_sent_at": sent_at,
                "attempts": 0,
                "verified": False,
            }
            st.info(
                "If this email is registered, a password reset code has been sent. "
                "Please check your inbox and spam folder."
            )

        if st.button("Send Reset Code", key="fp_send_code_btn"):
            if not reset_email or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", reset_email):
                st.error("Please enter a valid email address.")
            else:
                send_password_reset_code(reset_email)

        if st.session_state.get("pw_reset_state"):
            reset_data = st.session_state["pw_reset_state"]
            st.info(f"Resetting password for: **{reset_data['email']}**")
            remaining_cooldown = max(
                0,
                math.ceil(
                    reset_data["last_sent_at"]
                    + RESET_OTP_RESEND_COOLDOWN_SECONDS
                    - time.time()
                ),
            )

            if time.time() >= reset_data["expires_at"]:
                reset_data["verified"] = False
                st.session_state["pw_reset_state"] = reset_data
                st.warning("The reset code has expired. Request a new code to continue.")

            if not reset_data["verified"]:
                code_in = st.text_input("6-Digit Reset Code", max_chars=6, key="fp_code_in")
                if st.button(
                    "Verify Reset Code",
                    key="fp_verify_code_btn",
                    disabled=reset_data["attempts"] >= RESET_OTP_MAX_ATTEMPTS,
                ):
                    if time.time() >= reset_data["expires_at"]:
                        st.error("The reset code has expired. Request a new code to continue.")
                    elif reset_data["attempts"] >= RESET_OTP_MAX_ATTEMPTS:
                        st.error("Too many incorrect attempts. Request a new reset code.")
                    else:
                        submitted_hash = hashlib.sha256(code_in.strip().encode("utf-8")).hexdigest()
                        if len(code_in.strip()) != 6 or not code_in.strip().isdigit() or not hmac.compare_digest(
                            submitted_hash,
                            reset_data["otp_hash"],
                        ):
                            reset_data["attempts"] += 1
                            st.session_state["pw_reset_state"] = reset_data
                            st.error(
                                "Invalid reset code. "
                                f"Attempts remaining: {RESET_OTP_MAX_ATTEMPTS - reset_data['attempts']}."
                            )
                        else:
                            reset_data["verified"] = True
                            st.session_state["pw_reset_state"] = reset_data
                            st.success("Reset code verified. You can now choose a new password.")
                            st.rerun()

            if reset_data["verified"] and time.time() < reset_data["expires_at"]:
                new_p1 = st.text_input("New Password", type="password", key="fp_new_p1")
                new_p2 = st.text_input("Confirm New Password", type="password", key="fp_new_p2")
                if st.button("Confirm Password Reset 🔐", key="fp_confirm_btn"):
                    if time.time() >= reset_data["expires_at"]:
                        reset_data["verified"] = False
                        st.session_state["pw_reset_state"] = reset_data
                        st.error("The reset code has expired. Request a new code to continue.")
                    elif len(new_p1) < 6:
                        st.error("Password must be at least 6 characters.")
                    elif new_p1 != new_p2:
                        st.error("Passwords do not match.")
                    elif not reset_password_by_email(reset_data["email"], new_p1):
                        st.error("Password reset failed. Please request a new code and try again.")
                    else:
                        st.session_state.pop("pw_reset_state", None)
                        st.success("🎉 Password reset successfully! You can now sign in above.")
                        st.rerun()

            if remaining_cooldown:
                st.caption(f"You can request another code in {remaining_cooldown} seconds.")
            if st.button(
                "Resend Reset Code",
                key="fp_resend_code_btn",
                disabled=remaining_cooldown > 0,
            ):
                send_password_reset_code(reset_data["email"])

    st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

    col_nav1, col_nav2 = st.columns(2)
    with col_nav1:
        if st.button("📝 Create New Account", use_container_width=True, type="secondary"):
            st.switch_page("views/register.py")
    with col_nav2:
        if st.button("🏠 Return to Home", use_container_width=True, type="secondary"):
            st.switch_page("views/home.py")
