import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header

apply_custom_theme()
render_sidebar_header()

# Email verification is handled inside views/register.py (Step 2). This page is
# kept only as a safe landing spot for stale links: it never displays OTPs and
# always forwards the user to the real verification flow.

st.markdown('<div id="auth-layout-marker"></div>', unsafe_allow_html=True)
col_l, col_center, col_r = st.columns([1, 1.8, 1])

with col_center:
    pending = st.session_state.get("pending_registration")

    if not pending:
        st.markdown("""
        <div class="learnai-card" style="text-align: center; padding: 36px 24px;">
            <div style="font-size: 48px; margin-bottom: 12px;">🛡️</div>
            <h3 style="color: #0f172a; margin-bottom: 8px; font-weight: 700;">No Pending Verification Session</h3>
            <p style="color: #475569; font-size: 0.95rem; line-height: 1.5; margin-bottom: 24px;">
                Email verification happens on the registration page. Please start
                from there or sign in if you already have an account.
            </p>
        </div>
        """, unsafe_allow_html=True)

        col_b1, col_b2 = st.columns(2)
        with col_b1:
            if st.button("📝 Register Account", use_container_width=True):
                st.switch_page("views/register.py")
        with col_b2:
            if st.button("🔐 Sign In", use_container_width=True, type="secondary"):
                st.switch_page("views/login.py")
        st.stop()

    st.markdown("""
    <div style="text-align: center; margin-bottom: 20px;">
        <h2 style="font-weight: 800; color: #0f172a; margin-bottom: 6px;">Verify Your Email</h2>
        <p style="color: #475569; font-size: 0.95rem;">
            A verification is already in progress for
            <b>{email}</b>. Continue on the registration page to enter your code.
        </p>
    </div>
    """.format(email=pending.get("email", "your account")), unsafe_allow_html=True)

    st.markdown('<div class="learnai-card">', unsafe_allow_html=True)
    st.info(
        "For security, verification codes are never displayed on screen. "
        "Enter the 6-digit code sent to your email on the registration page."
    )
    if st.button("Continue to Verification", use_container_width=True, type="primary"):
        st.switch_page("views/register.py")
    st.markdown('</div>', unsafe_allow_html=True)

    if st.button("Cancel & Return", use_container_width=True, type="secondary"):
        st.session_state.pop("pending_registration", None)
        st.session_state["clear_registration_fields"] = True
        st.switch_page("views/register.py")
