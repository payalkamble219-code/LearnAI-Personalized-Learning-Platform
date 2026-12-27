import hashlib
import hmac
import math
import re
import sqlite3
import time

import streamlit as st
from database.data import (
    get_academic_programs,
    get_connection,
    hash_password,
    register_student,
)
from utils.email_otp import generate_otp, send_otp_email
from utils.ui_theme import apply_custom_theme, render_sidebar_header

OTP_EXPIRY_SECONDS = 5 * 60
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5
REGISTRATION_WIDGET_KEYS = (
    "registration_name",
    "registration_email",
    "registration_password",
    "registration_confirm_password",
    "registration_goal",
    "registration_skill_level",
    "registration_learner_category",
    "registration_program",
    "registration_academic_year",
    "registration_semester",
    "registration_terms",
    "registration_otp",
)

apply_custom_theme()
render_sidebar_header()
academic_programs = get_academic_programs()
program_codes = [item["code"] for item in academic_programs]

if st.session_state.pop("clear_registration_fields", False):
    for key in REGISTRATION_WIDGET_KEYS:
        st.session_state.pop(key, None)

st.markdown('<div id="auth-layout-marker"></div>', unsafe_allow_html=True)
col_l, col_center, col_r = st.columns([1, 2, 1])

with col_center:
    pending = st.session_state.get("pending_registration")

    st.markdown("""
    <div style="text-align: center; margin-bottom: 20px;">
        <div style="display: inline-flex; align-items: center; justify-content: center; gap: 8px; margin-bottom: 12px;">
            <span class="badge badge-primary">Step 1: Account Setup</span>
            <span style="color: #64748b;">→</span>
            <span class="badge" style="background: #f1f5f9; color: #64748b; border: 1px solid #e2e8f0;">Step 2: Verification</span>
        </div>
        <h2 style="font-weight: 800; color: #0f172a; margin-bottom: 6px;">Start Your AI Learning Journey</h2>
        <p style="color: #475569; font-size: 0.95rem;">Join LearnAI to unlock tailored study paths, interactive coding, and AI assessments.</p>
    </div>
    """, unsafe_allow_html=True)

    st.markdown('<div class="learnai-card">', unsafe_allow_html=True)

    with st.form("register_form"):
        st.markdown("<h4 style='color: #0f172a; margin-bottom: 14px; font-weight: 700;'>👤 Personal Information</h4>", unsafe_allow_html=True)
        name = st.text_input("Full Name", placeholder="e.g. Alex Morgan", key="registration_name")
        email = st.text_input("Email Address", placeholder="alex@example.com", key="registration_email")

        st.markdown("<h4 style='color: #0f172a; margin-top: 18px; margin-bottom: 14px; font-weight: 700;'>🎯 Learning Objectives</h4>", unsafe_allow_html=True)
        col_g1, col_g2 = st.columns(2)
        with col_g1:
            goal = st.selectbox(
                "Primary Target Role",
                ["AI Engineer", "Data Scientist", "LLM & Generative AI Specialist", "Machine Learning Researcher", "Software Engineer transitioning to AI"],
                key="registration_goal",
            )
        with col_g2:
            skill_level = st.selectbox(
                "Current Experience Level",
                ["Beginner (New to Python/AI)", "Intermediate (Some Python & ML)", "Advanced (Experienced Developer)"],
                key="registration_skill_level",
            )

        learner_category = st.selectbox(
            "Learner Category",
            ["current_college_student", "graduate_former_student", "external_learner"],
            format_func=lambda value: {
                "current_college_student": "Current college student",
                "graduate_former_student": "Graduate / former student",
                "external_learner": "External learner / self-learner",
            }[value],
            key="registration_learner_category",
        )
        program_code = None
        academic_year = None
        semester_or_year = None
        if learner_category != "external_learner":
            st.markdown('<div id="form-trio-marker"></div>', unsafe_allow_html=True)
            select_program, select_session, select_semester = st.columns(3)
            with select_program:
                program_code = st.selectbox(
                    "Academic Program",
                    [""] + program_codes,
                    format_func=lambda value: value or "Select program",
                    key="registration_program",
                ) or None
            with select_session:
                academic_year = st.text_input(
                    "Academic Session",
                    placeholder="e.g. 2026-27",
                    key="registration_academic_year",
                ).strip() or None
            with select_semester:
                semester_or_year = st.text_input(
                    "Semester",
                    placeholder="e.g. Semester 1",
                    key="registration_semester",
                ).strip() or None
            st.caption(
                "Academic session and semester are separate values. Enter the labels "
                "used by your institution; LearnAI does not assume program duration."
            )
        else:
            st.info("External learners can enroll in skill-based courses without a degree program.")

        st.markdown("<h4 style='color: #0f172a; margin-top: 18px; margin-bottom: 14px; font-weight: 700;'>🔐 Security</h4>", unsafe_allow_html=True)
        col_p1, col_p2 = st.columns(2)
        with col_p1:
            password = st.text_input("Password", type="password", placeholder="Min 6 characters", key="registration_password")
        with col_p2:
            confirm_password = st.text_input("Confirm Password", type="password", placeholder="Re-enter password", key="registration_confirm_password")

        agree = st.checkbox(
            "I agree to the LearnAI Terms of Service and Privacy Policy.",
            key="registration_terms",
        )

        st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
        submitted = st.form_submit_button(
            "Create Account & Send Verification Code ✨",
            use_container_width=True,
            disabled=bool(pending),
        )

    if submitted:
        name = name.strip()
        email = email.strip().lower()

        if not name:
            st.error("⚠️ Please enter your full name.")
        elif not email or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            st.error("⚠️ Please enter a valid email address.")
        elif not password or len(password) < 6:
            st.error("⚠️ Password must be at least 6 characters long.")
        elif password != confirm_password:
            st.error("⚠️ Passwords do not match. Please re-check.")
        elif learner_category == "current_college_student" and not all(
            (program_code, academic_year, semester_or_year)
        ):
            st.error("Current college students must provide program, academic session, and semester.")
        elif not agree:
            st.warning("⚠️ Please accept the Terms of Service to proceed.")
        else:
            conn = None
            database_error = False
            existing = None
            try:
                conn = get_connection()
                existing = conn.execute(
                    "SELECT id FROM students WHERE LOWER(email) = ?",
                    (email,),
                ).fetchone()
            except sqlite3.Error:
                database_error = True
                st.error("Could not check the account database. Please try again.")
            finally:
                if conn is not None:
                    conn.close()

            if existing:
                st.error("❌ An account with this email already exists. Please sign in.")
            elif not database_error:
                with st.spinner("Sending verification code to your email..."):
                    otp = generate_otp()
                    success, message, _ = send_otp_email(email, otp)

                if not success:
                    st.error(message)
                else:
                    now = time.time()
                    st.session_state["pending_registration"] = {
                        "name": name,
                        "email": email,
                        "password_hash": hash_password(password),
                        "goal": goal,
                        "skill_level": skill_level.split(" ")[0],
                        "learner_category": learner_category,
                        "program_code": program_code,
                        "academic_year": academic_year,
                        "semester_or_year": semester_or_year,
                        "otp_hash": hashlib.sha256(otp.encode("utf-8")).hexdigest(),
                        "expires_at": now + OTP_EXPIRY_SECONDS,
                        "last_sent_at": now,
                        "attempts": 0,
                    }
                    st.success(f"📧 Verification code sent to {email}.")

    pending = st.session_state.get("pending_registration")
    if pending:
        st.markdown("""
        <div style="text-align: center; margin: 20px 0;">
            <span class="badge badge-success">✓ Step 1: Details Saved</span>
            <span style="color: #64748b;">→</span>
            <span class="badge badge-primary">Step 2: Verification</span>
            <h3 style="color: #0f172a; margin: 12px 0 6px; font-weight: 800;">Verify Your Email</h3>
        </div>
        """, unsafe_allow_html=True)
        st.info(f"Enter the 6-digit code sent to **{pending['email']}**. It expires in 5 minutes.")

        with st.form("registration_otp_form"):
            otp_input = st.text_input(
                "6-Digit Verification Code",
                max_chars=6,
                placeholder="Enter code from your email",
                key="registration_otp",
            )
            verify_submitted = st.form_submit_button(
                "Verify OTP and Create Account",
                use_container_width=True,
                disabled=pending["attempts"] >= OTP_MAX_ATTEMPTS,
            )

        if verify_submitted:
            now = time.time()
            if now >= pending["expires_at"]:
                st.error("This verification code has expired. Request a new code to continue.")
            elif pending["attempts"] >= OTP_MAX_ATTEMPTS:
                st.error("Too many incorrect attempts. Please request a new verification code.")
            elif not otp_input.strip().isdigit() or len(otp_input.strip()) != 6:
                pending["attempts"] += 1
                st.session_state["pending_registration"] = pending
                st.error(f"Enter the 6-digit code from your email. Attempts remaining: {OTP_MAX_ATTEMPTS - pending['attempts']}.")
            elif not hmac.compare_digest(
                hashlib.sha256(otp_input.strip().encode("utf-8")).hexdigest(),
                pending["otp_hash"],
            ):
                pending["attempts"] += 1
                st.session_state["pending_registration"] = pending
                st.error(f"Incorrect verification code. Attempts remaining: {OTP_MAX_ATTEMPTS - pending['attempts']}.")
            else:
                try:
                    register_student(
                        name=pending["name"],
                        email=pending["email"],
                        password_hash=pending["password_hash"],
                        goal=pending["goal"],
                        skill_level=pending["skill_level"],
                        learner_category=pending["learner_category"],
                        program_code=pending["program_code"],
                        academic_year=pending["academic_year"],
                        semester_or_year=pending["semester_or_year"],
                    )
                except sqlite3.IntegrityError:
                    st.session_state.pop("pending_registration", None)
                    st.error("❌ An account with this email already exists. Please sign in.")
                except sqlite3.Error:
                    st.error("❌ Account creation failed. Your verification is still pending; please try again.")
                else:
                    st.session_state.pop("pending_registration", None)
                    st.session_state["clear_registration_fields"] = True
                    st.success("🎉 Email verified and account created successfully!")
                    st.switch_page("views/login.py")

        remaining_cooldown = max(
            0,
            math.ceil(pending["last_sent_at"] + OTP_RESEND_COOLDOWN_SECONDS - time.time()),
        )
        if remaining_cooldown:
            st.caption(f"You can request another code in {remaining_cooldown} seconds.")
        if st.button("Resend Verification Code", disabled=remaining_cooldown > 0):
            with st.spinner("Sending a new verification code..."):
                new_otp = generate_otp()
                success, message, _ = send_otp_email(pending["email"], new_otp)

            if not success:
                st.error(message)
            else:
                now = time.time()
                pending.update({
                    "otp_hash": hashlib.sha256(new_otp.encode("utf-8")).hexdigest(),
                    "expires_at": now + OTP_EXPIRY_SECONDS,
                    "last_sent_at": now,
                    "attempts": 0,
                })
                st.session_state["pending_registration"] = pending
                st.success("A new verification code was sent to your email.")
                st.rerun()

        if st.button("Cancel Registration", type="secondary"):
            st.session_state.pop("pending_registration", None)
            st.session_state["clear_registration_fields"] = True
            st.rerun()

    st.markdown('</div>', unsafe_allow_html=True)

    col_nav1, col_nav2 = st.columns(2)
    with col_nav1:
        if st.button("Already have an account? Sign In", use_container_width=True, type="secondary"):
            st.switch_page("views/login.py")
    with col_nav2:
        if st.button("🏠 Back to Home", use_container_width=True, type="secondary"):
            st.switch_page("views/home.py")
