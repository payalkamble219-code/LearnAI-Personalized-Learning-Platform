import streamlit as st
import importlib
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.formatting import fmt_marks
import database.data as db

if not hasattr(db, "get_student_certificates"):
    importlib.reload(db)

get_student_by_id = db.get_student_by_id
get_student_certificates = db.get_student_certificates
get_certificate_by_code = db.get_certificate_by_code
get_student_enrollments = db.get_student_enrollments

apply_custom_theme()
render_sidebar_header()

is_logged_in = bool(st.session_state.get("logged_in") and st.session_state.get("user"))

if is_logged_in:
    student_id = st.session_state["user"]["id"]
    student = get_student_by_id(student_id) or st.session_state["user"]
    earned_certs = get_student_certificates(student_id)
    enrollments = get_student_enrollments(student_id)
else:
    student_id = None
    student = None
    earned_certs = []
    enrollments = []

st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <h2 style="margin: 0; color: #0f172a; font-weight: 800;">🎓 Verified Course Certificates & Credentials</h2>
    <p style="color: #475569; font-size: 0.95rem; margin-top: 6px; margin-bottom: 0;">
        Earn industry-standard, tamper-proof academic certificates upon 100% curriculum mastery. Verify, export, and showcase your achievements.
    </p>
</div>
""", unsafe_allow_html=True)

if is_logged_in:
    tab_my_certs, tab_verify, tab_in_progress = st.tabs([
        f"🏆 My Earned Certificates ({len(earned_certs)})",
        "🔍 Verify Certificate Credential",
        "⏳ Tracks in Progress"
    ])
else:
    tab_verify, tab_my_certs, tab_in_progress = st.tabs([
        "🔍 Verify Certificate Credential",
        "🏆 My Earned Certificates",
        "⏳ Tracks in Progress"
    ])

def render_certificate_card(cert):
    """Renders a beautifully styled, printable institutional certificate."""
    exam_line = ""
    if cert.get("exam_result"):
        exam_line = (
            f'<div style="background:#eff6ff;border:1px solid #bfdbfe;'
            f'border-radius:10px;display:inline-block;padding:8px 18px;'
            f'margin:-14px 0 20px;font-family:sans-serif;">'
            f'<span style="color:#64748b;font-size:.82rem;font-weight:700;">'
            f'Final Examination:</span> '
            f'<b style="color:#1d4ed8;">'
            f'{cert["exam_result"]} • {fmt_marks(cert.get("exam_total_awarded") or 0)}/'
            f'{fmt_marks(cert.get("exam_total_max") or 70)} • '
            f'{fmt_marks(cert.get("exam_percentage") or 0)}%</b></div>'
        )
    cert_html = f"""<style>
@media (max-width: 640px) {{
    .cert-card {{ padding: 22px 14px !important; }}
    .cert-card h1 {{ font-size: 1.45rem !important; letter-spacing: 0.5px !important; }}
    .cert-card .cert-student {{ font-size: 1.35rem !important; padding: 0 8px 4px 8px !important; }}
    .cert-card .cert-sigs {{ flex-wrap: wrap !important; gap: 20px !important; justify-content: center !important; }}
    .cert-card .cert-hash {{ word-break: break-all; }}
    .cert-card .cert-corner {{ position: static !important; display: inline-block; margin: 2px 10px 2px 0; }}
}}
</style>
<div class="cert-card" style="background: #ffffff; border: 8px double #d97706; border-radius: 18px; padding: 40px 32px; margin-bottom: 24px; box-shadow: 0 8px 30px rgba(0,0,0,0.06); text-align: center; position: relative; font-family: 'Georgia', serif;">
<div class="cert-corner" style="position: absolute; top: 16px; left: 24px; font-size: 0.82rem; font-family: sans-serif; color: #64748b; font-weight: 700; letter-spacing: 1px;">
VERIFIED CREDENTIAL ID: <span style="color: #0f172a;">{cert['certificate_code']}</span>
</div>
<div class="cert-corner" style="position: absolute; top: 16px; right: 24px; font-size: 0.82rem; font-family: sans-serif; color: #059669; font-weight: 700;">
✓ SHA256 BLOCK-VALIDATED
</div>

<div style="margin-top: 14px; margin-bottom: 8px;">
<span style="font-size: 42px;">🎓</span>
</div>

<div style="font-size: 0.9rem; text-transform: uppercase; letter-spacing: 4px; color: #94a3b8; font-family: sans-serif; font-weight: 700;">
LearnAI Academy of Intelligent Systems
</div>

<h1 style="font-size: 2.2rem; color: #0f172a; margin: 12px 0 6px 0; font-family: 'Times New Roman', serif; font-weight: 900; letter-spacing: 1px;">
CERTIFICATE OF COMPLETION
</h1>

<div style="font-size: 0.95rem; color: #64748b; font-style: italic; margin-bottom: 16px;">
This hereby certifies and formally acknowledges that
</div>

<div class="cert-student" style="font-size: 2rem; color: #4f46e5; font-weight: 800; font-family: sans-serif; border-bottom: 2px solid #cbd5e1; display: inline-block; padding: 0 40px 6px 40px; margin-bottom: 14px;">
{cert['student_name']}
</div>

<div style="font-size: 1rem; color: #334155; line-height: 1.6; max-width: 720px; margin: 0 auto 20px auto; font-family: sans-serif;">
has successfully fulfilled all rigorous lesson, diagnostic assessment, and full curriculum requirements for
<br>
<b style="color: #0f172a; font-size: 1.25rem;">{cert['course_title']}</b>
</div>

{exam_line}

<div style="background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 12px; display: inline-block; padding: 8px 24px; margin-bottom: 28px; font-family: sans-serif;">
<span style="font-size: 0.85rem; color: #64748b; font-weight: 600;">Academic Distinction:</span>
<b style="color: #d97706; font-size: 0.95rem; margin-left: 6px;">⭐ {cert['grade_honors']}</b>
</div>

<div class="cert-sigs" style="display: flex; justify-content: space-around; align-items: flex-end; margin-top: 20px; padding-top: 20px; border-top: 1px solid #f1f5f9; font-family: sans-serif;">
<div style="text-align: center;">
<div style="font-family: 'Brush Script MT', cursive, sans-serif; font-size: 1.5rem; color: #1e293b; margin-bottom: 2px;">
Dr. Sarah Jenkins
</div>
<div style="width: 140px; height: 1px; background: #94a3b8; margin: 0 auto 4px auto;"></div>
<div style="font-size: 0.75rem; color: #64748b; font-weight: 700; text-transform: uppercase;">Director of Curriculum</div>
</div>

<div style="text-align: center;">
<div style="border: 2px solid #d97706; background: #fffbeb; width: 68px; height: 68px; border-radius: 50%; display: flex; align-items: center; justify-content: center; margin: 0 auto; box-shadow: 0 0 0 4px rgba(217,119,6,0.15);">
<div style="font-size: 26px;">🛡️</div>
</div>
<div style="font-size: 0.68rem; color: #92400e; font-weight: 800; margin-top: 6px; letter-spacing: 1px;">LEARNAI SEAL</div>
</div>

<div style="text-align: center;">
<div style="font-family: 'Brush Script MT', cursive, sans-serif; font-size: 1.5rem; color: #1e293b; margin-bottom: 2px;">
Prof. Rajesh Sharma
</div>
<div style="width: 140px; height: 1px; background: #94a3b8; margin: 0 auto 4px auto;"></div>
<div style="font-size: 0.75rem; color: #64748b; font-weight: 700; text-transform: uppercase;">Faculty Academic Lead</div>
</div>
</div>

<div class="cert-hash" style="display: flex; justify-content: space-between; align-items: center; margin-top: 24px; padding-top: 12px; border-top: 1px solid #f8fafc; font-family: sans-serif; font-size: 0.75rem; color: #94a3b8; flex-wrap: wrap; gap: 6px;">
<div>Issued Date: <b style="color: #64748b;">{cert['issue_date']}</b></div>
<div>Integrity Hash: <code style="background: #f1f5f9; padding: 2px 6px; border-radius: 4px; color: #475569;">{cert['verification_hash']}</code></div>
</div>
</div>"""
    st.html(cert_html)

    # Printable HTML download
    export_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>LearnAI Certificate - {cert['certificate_code']}</title>
<style>
    body {{ margin: 0; padding: 40px; background: #f8fafc; font-family: 'Georgia', serif; }}
    .cert-box {{ max-width: 900px; margin: 0 auto; background: #fff; border: 12px double #d97706; padding: 60px 40px; box-shadow: 0 10px 30px rgba(0,0,0,0.1); text-align: center; }}
    h1 {{ font-size: 38px; color: #0f172a; margin: 20px 0 10px; font-family: 'Times New Roman', serif; }}
    .student {{ font-size: 32px; color: #4f46e5; font-family: sans-serif; font-weight: bold; border-bottom: 2px solid #cbd5e1; display: inline-block; padding: 0 40px 6px; margin: 20px 0; }}
    .course {{ font-size: 24px; color: #0f172a; font-weight: bold; font-family: sans-serif; }}
    .footer {{ display: flex; justify-content: space-between; margin-top: 60px; font-family: sans-serif; }}
    @media (max-width: 640px) {{
        body {{ padding: 16px; }}
        .cert-box {{ padding: 28px 14px; border-width: 6px; }}
        h1 {{ font-size: 26px; }}
        .student {{ font-size: 22px; padding: 0 10px 4px; }}
        .course {{ font-size: 18px; }}
        .footer {{ flex-direction: column; gap: 14px; align-items: center; }}
    }}
</style>
</head>
<body>
<div class="cert-box">
    <div style="letter-spacing: 4px; color: #94a3b8; font-family: sans-serif; text-transform: uppercase;">LearnAI Academy of Intelligent Systems</div>
    <h1>CERTIFICATE OF COMPLETION</h1>
    <p style="font-style: italic; color: #64748b;">This certifies that</p>
    <div class="student">{cert['student_name']}</div>
    <p style="font-family: sans-serif; font-size: 16px; color: #334155;">has fulfilled all requirements and mastered the curriculum for</p>
    <div class="course">{cert['course_title']}</div>
    <p style="margin-top:12px;font-family:sans-serif;color:#1d4ed8;font-weight:bold;">Final Examination: {cert.get('exam_result') or 'PASS'} • {fmt_marks(cert.get('exam_total_awarded') or 0)}/{fmt_marks(cert.get('exam_total_max') or 70)} • {fmt_marks(cert.get('exam_percentage') or 0)}%</p>
    <p style="margin-top: 20px; font-family: sans-serif; color: #d97706; font-weight: bold;">⭐ {cert['grade_honors']}</p>
    <div class="footer">
        <div><b>Dr. Sarah Jenkins</b><br><small>Director of Curriculum</small></div>
        <div><b>ID: {cert['certificate_code']}</b><br><small>Hash: {cert['verification_hash']}</small></div>
        <div><b>Prof. Rajesh Sharma</b><br><small>Faculty Lead</small></div>
    </div>
</div>
</body>
</html>"""

    col_d1, col_d2 = st.columns([1, 1])
    with col_d1:
        st.download_button(
            label="📥 Download Printable Certificate (.html)",
            data=export_html,
            file_name=f"LearnAI_Certificate_{cert['certificate_code']}.html",
            mime="text/html",
            use_container_width=True,
            key=f"dl_cert_{cert['id']}"
        )
        try:
            from utils.certificate_pdf import build_certificate_pdf
            st.download_button(
                label="📄 Download Certificate (PDF)",
                data=build_certificate_pdf(cert),
                file_name=f"LearnAI_Certificate_{cert['certificate_code']}.pdf",
                mime="application/pdf",
                use_container_width=True,
                key=f"dl_cert_pdf_{cert['id']}"
            )
        except Exception as _pdf_err:
            st.caption(f"PDF export unavailable: {_pdf_err}")
    with col_d2:
        st.caption(f"🔒 Tamper-evident credential verification code: **{cert['certificate_code']}**")

# -------------------------------------------------------------
# TAB: MY EARNED CERTIFICATES
# -------------------------------------------------------------
with tab_my_certs:
    if not is_logged_in:
        st.info("🔒 Please sign in to view and download your earned course certificates.")
        if st.button("Proceed to Student Sign In 🔐", key="btn_cert_login", type="primary"):
            st.switch_page("views/login.py")
    elif not earned_certs:
        st.info("🎯 You have not earned any certificates yet. Complete 100% of any curriculum track to automatically unlock and receive your official certificate!")
    else:
        for cert in earned_certs:
            render_certificate_card(cert)
            st.markdown("<hr style='border: 1px solid #e2e8f0; margin: 30px 0;'>", unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB: VERIFY CREDENTIAL
# -------------------------------------------------------------
with tab_verify:
    st.markdown('<div class="learnai-card">', unsafe_allow_html=True)
    st.markdown("<h4 style='color: #0f172a; font-weight: 700;'>🔍 Official Credential Integrity Verification</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Employers, academic institutions, and recruiters can enter any LearnAI Certificate Code to verify authenticity.</p>", unsafe_allow_html=True)

    code_input = st.text_input("Enter Certificate Code:", placeholder="e.g. LAI-2026-XXXX-0000")
    if st.button("Verify Credential Authenticity 🛡️", use_container_width=True):
        from utils.rate_limit import verification_client_key
        _ck = verification_client_key()
        if db.cert_verify_throttled(_ck):
            st.warning("Too many failed verification attempts. Please try again later.")
        else:
            res = get_certificate_by_code(code_input)
            db.record_cert_verify_attempt(_ck, code_input, bool(res))
            if res:
                st.success(f"✅ **AUTHENTIC CERTIFICATE VERIFIED!**")
                st.markdown(f"""
                <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 12px; padding: 16px; margin-top: 12px;">
                    <div style="font-weight: 800; color: #166534; font-size: 1.05rem;">Student: {res['student_name']}</div>
                    <div style="color: #15803d; font-size: 0.95rem; margin-top: 4px;">Curriculum: <b>{res['course_title']}</b> ({res['level']})</div>
                    <div style="color: #4b5563; font-size: 0.85rem; margin-top: 4px;">Distinction: <b>{res['grade_honors']}</b></div>
                    <div style="color: #6b7280; font-size: 0.8rem; margin-top: 6px;">Issue Date: {res['issue_date']} • Code: <code>{res['certificate_code']}</code></div>
                </div>
                """, unsafe_allow_html=True)
            else:
                st.error(f"❌ Certificate code '{code_input}' was not found in the verified database.")
    st.markdown('</div>', unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB: IN PROGRESS TRACKS
# -------------------------------------------------------------
with tab_in_progress:
    if not is_logged_in:
        st.info("🔒 Please sign in to view your enrolled track milestones.")
        if st.button("Proceed to Sign In 🔐", key="btn_inprog_login"):
            st.switch_page("views/login.py")
    else:
        st.markdown("<h4 style='color: #0f172a; font-weight: 700;'>⏳ Unlock Next Certificates</h4>", unsafe_allow_html=True)
        st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Complete remaining lessons to reach 100% and generate your official credential.</p>", unsafe_allow_html=True)

    in_prog = [e for e in enrollments if e["progress_pct"] < 100]
    if not in_prog:
        st.success("🎉 You have mastered all currently enrolled tracks! Explore new catalog tracks to earn more credentials.")
    else:
        for course in in_prog:
            remaining_pct = 100 - course["progress_pct"]
            st.markdown(f"""
            <div class="learnai-card" style="margin-bottom: 14px;">
                <div style="display: flex; justify-content: space-between; align-items: center;">
                    <div style="display: flex; align-items: center; gap: 12px;">
                        <span style="font-size: 32px;">{course['icon']}</span>
                        <div>
                            <h4 style="margin: 0; color: #0f172a; font-weight: 700;">{course['title']}</h4>
                            <div style="color: #64748b; font-size: 0.85rem;">Level: {course['level']} • {len(course['completed_modules'])}/{len(course['modules'])} Modules Completed</div>
                        </div>
                    </div>
                    <div style="text-align: right;">
                        <span class="badge badge-primary">{course['progress_pct']}% Done</span>
                    </div>
                </div>
                <div style="margin-top: 12px;">
                    <div style="display: flex; justify-content: space-between; font-size: 0.8rem; color: #64748b; margin-bottom: 4px;">
                        <span>Progress to Certificate</span>
                        <span><b>{remaining_pct}%</b> remaining</span>
                    </div>
                </div>
            </div>
            """, unsafe_allow_html=True)
            st.progress(course["progress_pct"] / 100.0)
            if st.button(f"Resume {course['title']} ▶️", key=f"resume_cert_{course['id']}"):
                st.session_state["selected_course_id"] = course["id"]
                st.switch_page("views/courses.py")
            st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
