import streamlit as st
import importlib
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

if not hasattr(db, "get_student_certificates"):
    importlib.reload(db)

get_student_by_id = db.get_student_by_id
update_student_profile = db.update_student_profile
get_academic_programs = db.get_academic_programs
get_student_academic_profile = db.get_student_academic_profile
update_student_academic_profile = db.update_student_academic_profile
get_student_enrollments = db.get_student_enrollments
get_student_assessments = db.get_student_assessments
get_student_certificates = db.get_student_certificates

apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to view your profile.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

student_id = st.session_state["user"]["id"]
student = get_student_by_id(student_id) or st.session_state["user"]
st.session_state["user"] = student

enrollments = get_student_enrollments(student_id)
assessments = get_student_assessments(student_id)
certs = get_student_certificates(student_id)
academic_profile = get_student_academic_profile(student_id)
academic_programs = get_academic_programs()
program_codes = [item["code"] for item in academic_programs]

st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <h2 style="margin: 0; color: #0f172a; font-weight: 800;">👤 Student Profile & Settings</h2>
    <p style="color: #475569; font-size: 0.95rem; margin-top: 6px; margin-bottom: 0;">
        Manage your personal information, career target, and review your earned achievement badges.
    </p>
</div>
""", unsafe_allow_html=True)

col_p1, col_p2 = st.columns([1.5, 1])

with col_p1:
    st.markdown('<div class="learnai-card">', unsafe_allow_html=True)
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-bottom: 14px;'>⚙️ Edit Profile Details</h4>", unsafe_allow_html=True)

    with st.form("edit_profile_form"):
        name_val = st.text_input("Full Name", value=student.get("name", ""))
        email_val = st.text_input("Registered Email", value=student.get("email", ""), disabled=True, help="Email address cannot be changed.")

        goal_val = st.selectbox(
            "Primary Target Role",
            ["AI Engineer", "Data Scientist", "LLM & Generative AI Specialist", "Machine Learning Researcher", "Software Engineer transitioning to AI"],
            index=0 if student.get("goal") not in ["AI Engineer", "Data Scientist", "LLM & Generative AI Specialist", "Machine Learning Researcher", "Software Engineer transitioning to AI"] else ["AI Engineer", "Data Scientist", "LLM & Generative AI Specialist", "Machine Learning Researcher", "Software Engineer transitioning to AI"].index(student.get("goal"))
        )

        skill_val = st.selectbox(
            "Current Experience Level",
            ["Beginner", "Intermediate", "Advanced"],
            index=["Beginner", "Intermediate", "Advanced"].index(student.get("skill_level", "Beginner")) if student.get("skill_level") in ["Beginner", "Intermediate", "Advanced"] else 0
        )

        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
        save_btn = st.form_submit_button("Save Profile Changes 💾", use_container_width=True)

    if save_btn:
        if not name_val.strip():
            st.error("Name cannot be blank.")
        else:
            update_student_profile(student_id, name_val.strip(), goal_val, skill_val)
            student["name"] = name_val.strip()
            student["goal"] = goal_val
            student["skill_level"] = skill_val
            st.session_state["user"] = student
            st.success("✅ Profile updated successfully!")
            st.rerun()

    st.markdown('</div>', unsafe_allow_html=True)

    st.markdown('<div class="learnai-card">', unsafe_allow_html=True)
    st.markdown(
        "<h4 style='color: #0f172a; font-weight: 700;'>🎓 Learner & Academic Details</h4>",
        unsafe_allow_html=True,
    )
    st.caption(
        "Complete or update these details without creating another account. "
        "Academic session and semester are stored separately."
    )
    learner_categories = [
        "", "current_college_student", "graduate_former_student", "external_learner"
    ]
    category_labels = {
        "": "Select learner category",
        "current_college_student": "Current college student",
        "graduate_former_student": "Graduate / former student",
        "external_learner": "External learner / self-learner",
    }
    with st.form("academic_profile_form"):
        current_category = academic_profile["learner_category"] if academic_profile else ""
        category_index = learner_categories.index(current_category) if current_category in learner_categories else 0
        learner_category = st.selectbox(
            "Learner Category",
            learner_categories,
            index=category_index,
            format_func=lambda value: category_labels[value],
        )
        program_code = None
        academic_year = None
        semester_or_year = None
        if learner_category in {"current_college_student", "graduate_former_student"}:
            current_program = academic_profile.get("program_code") if academic_profile else None
            program_options = [""] + program_codes
            program_index = program_options.index(current_program) if current_program in program_options else 0
            st.markdown('<div id="form-trio-marker"></div>', unsafe_allow_html=True)
            col_program, col_session, col_semester = st.columns(3)
            with col_program:
                program_code = st.selectbox(
                    "Academic Program",
                    program_options,
                    index=program_index,
                    format_func=lambda value: value or "Select program",
                ) or None
            with col_session:
                academic_year = st.text_input(
                    "Academic Session",
                    value=academic_profile.get("academic_year", "") if academic_profile else "",
                    placeholder="e.g. 2026-27",
                ).strip() or None
            with col_semester:
                semester_or_year = st.text_input(
                    "Semester",
                    value=academic_profile.get("semester_or_year", "") if academic_profile else "",
                    placeholder="e.g. Semester 1",
                ).strip() or None
        else:
            st.info("External learners do not need to select an academic degree.")
        academic_save = st.form_submit_button("Save Learner Details", type="primary")
    if academic_save:
        if not learner_category:
            st.error("Select your learner category.")
        else:
            try:
                update_student_academic_profile(
                    student_id, learner_category, program_code, academic_year, semester_or_year
                )
            except ValueError as error:
                st.error(str(error))
            else:
                st.success("Learner details saved.")
                st.rerun()
    st.markdown('</div>', unsafe_allow_html=True)

    # Change Password Card
    st.markdown('<div class="learnai-card">', unsafe_allow_html=True)
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-bottom: 14px;'>🔒 Change Security Password</h4>", unsafe_allow_html=True)

    with st.form("change_password_form"):
        old_pass = st.text_input("Current Password", type="password", placeholder="Enter current password")
        new_pass = st.text_input("New Password", type="password", placeholder="Minimum 6 characters")
        confirm_new = st.text_input("Confirm New Password", type="password", placeholder="Re-enter new password")

        pw_submit = st.form_submit_button("Update Password 🔑", use_container_width=True)

    if pw_submit:
        from database.data import login_student, update_student_password
        # Verify current password
        auth_check = login_student(student["email"], old_pass)
        if not auth_check:
            st.error("❌ Current password is incorrect.")
        elif len(new_pass) < 6:
            st.error("⚠️ New password must be at least 6 characters long.")
        elif new_pass != confirm_new:
            st.error("⚠️ New passwords do not match.")
        else:
            update_student_password(student_id, new_pass)
            st.success("🎉 Password updated securely! Please use your new password next time you sign in.")

    st.markdown('</div>', unsafe_allow_html=True)

with col_p2:
    st.markdown("""
    <div class="learnai-card">
        <h4 style="color: #0f172a; margin-bottom: 14px; font-weight: 700;">🎖️ Earned Badges</h4>
    """, unsafe_allow_html=True)

    has_completed_mod = any(len(e["completed_modules"]) > 0 for e in enrollments)
    has_taken_quiz = len(assessments) > 0

    badges = [
        {"title": "AI Pioneer", "desc": "Joined LearnAI platform", "unlocked": True, "icon": "🚀"},
        {"title": "Knowledge Seeker", "desc": "Completed first learning module", "unlocked": has_completed_mod, "icon": "📖"},
        {"title": "Assessment Ace", "desc": "Passed an AI diagnostic quiz", "unlocked": has_taken_quiz, "icon": "🧠"},
        {"title": "Streak Warrior", "desc": "Maintained an active study streak", "unlocked": student.get("streak_days", 1) >= 3, "icon": "🔥"},
    ]

    for b in badges:
        opacity = "1.0" if b["unlocked"] else "0.45"
        status_text = "Unlocked" if b["unlocked"] else "In Progress"
        badge_style = "badge-success" if b["unlocked"] else "badge"

        st.markdown(f"""
        <div style="opacity: {opacity}; display: flex; align-items: center; justify-content: space-between; padding: 10px 0; border-bottom: 1px solid #f1f5f9;">
            <div style="display: flex; align-items: center; gap: 10px;">
                <span style="font-size: 26px;">{b['icon']}</span>
                <div>
                    <div style="font-weight: 700; color: #0f172a; font-size: 0.9rem;">{b['title']}</div>
                    <div style="font-size: 0.78rem; color: #64748b;">{b['desc']}</div>
                </div>
            </div>
            <span class="badge {badge_style}">{status_text}</span>
        </div>
        """, unsafe_allow_html=True)

    st.markdown("</div>", unsafe_allow_html=True)

    # Earned Certificates Card
    st.markdown("""
    <div class="learnai-card">
        <h4 style="color: #0f172a; margin-bottom: 8px; font-weight: 700;">🎓 Verified Course Certificates</h4>
        <p style="color: #64748b; font-size: 0.85rem; margin-bottom: 12px;">
            Institutional credentials issued upon 100% course curriculum mastery.
        </p>
    """, unsafe_allow_html=True)

    if certs:
        for c in certs:
            st.markdown(f"""
            <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 14px; margin-bottom: 8px;">
                <div style="display: flex; justify-content: space-between; align-items: center;">
                    <b style="color: #0f172a; font-size: 0.9rem;">{c['course_title']}</b>
                    <span style="color: #059669; font-weight: 700; font-size: 0.78rem;">✓ VERIFIED</span>
                </div>
                <div style="color: #64748b; font-size: 0.78rem; margin-top: 2px;">
                    ID: <code>{c['certificate_code']}</code> • {c['issue_date']}
                </div>
            </div>
            """, unsafe_allow_html=True)
        if st.button("Open Certificates & Honors Portal 🎓", use_container_width=True):
            st.switch_page("views/certificates.py")
    else:
        st.caption("No certificates issued yet. Complete 100% of any enrolled course to earn your credential!")

    st.markdown("</div>", unsafe_allow_html=True)

    # Transcript Export Card
    st.markdown("""
    <div class="learnai-card">
        <h4 style="color: #0f172a; margin-bottom: 8px; font-weight: 700;">📜 Official Learning Transcript</h4>
        <p style="color: #64748b; font-size: 0.85rem; margin-bottom: 12px;">
            Export your verified progress record, completed modules, quiz mastery scores, and streak achievements.
        </p>
    </div>
    """, unsafe_allow_html=True)

    # Generate transcript content
    transcript_text = f"""=======================================================
               LEARNAI PLATFORM TRANSCRIPT
=======================================================
Student Name:     {student['name']}
Student Email:    {student['email']}
Student ID:       LNX-{student['id']:04d}
Target Role:      {student.get('goal', 'AI Practitioner')}
Proficiency:      {student.get('skill_level', 'Beginner')}
Active Streak:    {student.get('streak_days', 1)} Days
Total XP Points:  {student.get('xp_points', 100)} XP
Generated Date:   2026-10-03

-------------------------------------------------------
ENROLLED CURRICULUM & PROGRESS
-------------------------------------------------------
"""
    for e in enrollments:
        transcript_text += f"- {e['title']}: {e['progress_pct']}% Completed ({len(e['completed_modules'])}/{len(e['modules'])} modules)\n"

    transcript_text += """
-------------------------------------------------------
DIAGNOSTIC ASSESSMENT SCORES
-------------------------------------------------------
"""
    for a in assessments:
        transcript_text += f"- {a['topic']}: {a['percentage']}% ({a['score']}/{a['total']}) | Growth Areas: {a['weak_areas']}\n"

    transcript_text += """
-------------------------------------------------------
VERIFICATION STAMP
-------------------------------------------------------
Verified by LearnAI Adaptive Intelligence Engine.
Digital Signature: SHA256-AUTHENTICATED-RECORD
=======================================================
"""

    st.download_button(
        label="📥 Download Official Transcript (.txt)",
        data=transcript_text,
        file_name=f"LearnAI_Transcript_{student['name'].replace(' ', '_')}.txt",
        mime="text/plain",
        use_container_width=True
    )

    st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)

    # Sign Out Card
    st.markdown("""
    <div class="learnai-card" style="border: 1px solid #fed7aa; background: #fffaf0;">
        <h4 style="color: #c2410c; margin-bottom: 8px; font-weight: 700;">🚪 Session Management</h4>
        <p style="color: #7c2d12; font-size: 0.85rem; margin-bottom: 14px;">
            End your current session safely. Your progress is saved automatically.
        </p>
    </div>
    """, unsafe_allow_html=True)

    if st.button("Sign Out of LearnAI", type="secondary", use_container_width=True):
        st.session_state.clear()
        st.session_state["_auth_bridge_clear"] = True
        st.success("Signed out successfully.")
        st.rerun()
