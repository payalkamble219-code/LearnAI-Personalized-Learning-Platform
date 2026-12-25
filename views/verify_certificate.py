import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

apply_custom_theme(); render_sidebar_header()
st.markdown("### 🔍 Verify Certificate")
code = st.text_input("Certificate code").strip()
if st.button("Verify"):
    if not code:
        st.error("Enter a certificate code.")
    else:
        result = db.get_certificate_by_code(code)
        if result:
            st.success("Certificate verified")
            st.json(result)
        else:
            st.error("Certificate not found or invalid.")
