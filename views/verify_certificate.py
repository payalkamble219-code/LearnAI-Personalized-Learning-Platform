import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.rate_limit import verification_client_key
import database.data as db

apply_custom_theme(); render_sidebar_header()
st.markdown("### 🔍 Verify Certificate")
st.markdown(
    "<p style='color: #64748b;'>Enter a LearnAI certificate code to confirm it is authentic. "
    "Only minimal verification details are shown.</p>",
    unsafe_allow_html=True,
)
code = st.text_input("Certificate code", placeholder="e.g. LAI-2026-XXXX-0000").strip()
if st.button("Verify"):
    if not code:
        st.error("Enter a certificate code.")
    else:
        client_key = verification_client_key()
        if db.cert_verify_throttled(client_key):
            st.warning(
                "Too many failed verification attempts. Please try again later."
            )
        else:
            result = db.get_certificate_by_code(code)
            db.record_cert_verify_attempt(client_key, code, bool(result))
            if result:
                st.success("Certificate verified — authentic LearnAI credential.")
                st.markdown(f"""
                <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 12px; padding: 16px; margin-top: 12px;">
                    <div style="font-weight: 800; color: #166534; font-size: 1.05rem;">{result['student_name']}</div>
                    <div style="color: #15803d; font-size: 0.95rem; margin-top: 4px;">Curriculum: <b>{result['course_title']}</b> ({result['level']})</div>
                    <div style="color: #4b5563; font-size: 0.85rem; margin-top: 4px;">Honors: <b>{result['grade_honors']}</b></div>
                    <div style="color: #6b7280; font-size: 0.8rem; margin-top: 6px;">Issue Date: {result['issue_date']} • Code: <code>{result['certificate_code']}</code></div>
                </div>
                """, unsafe_allow_html=True)
            else:
                st.error("Certificate not found or invalid.")
