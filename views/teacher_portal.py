import html
import io
import json
import sqlite3
import streamlit as st
import importlib
from datetime import date
from pypdf import PdfReader
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.formatting import fmt_marks
from utils.config import get_config_value
import pandas as pd
from utils import assignment_eval
from utils.course_generation import (
    generate_course_outline,
    prepare_outline_for_storage,
    validate_course_outline,
)
import database.data as db
from utils.session_roles import clear_other_role_sessions

DEMO_TEACHER_EMAIL = get_config_value("LEARNAI_DEMO_TEACHER_EMAIL")
DEMO_TEACHER_PASSWORD = get_config_value("LEARNAI_DEMO_TEACHER_PASSWORD")

# Ensure module functions are dynamically reloaded if cached
if not hasattr(db, "authenticate_teacher"):
    importlib.reload(db)

authenticate_teacher = getattr(db, "authenticate_teacher", db.authenticate_teacher)
register_teacher = getattr(db, "register_teacher", db.register_teacher)
get_all_assignments = getattr(db, "get_all_assignments", db.get_all_assignments)
create_assignment = getattr(db, "create_assignment", db.create_assignment)
get_assignment_submissions = getattr(db, "get_assignment_submissions", db.get_assignment_submissions)
get_assignment_roster = getattr(db, "get_assignment_roster", db.get_assignment_roster)
grade_student_submission = getattr(db, "grade_student_submission", db.grade_student_submission)
get_all_students_full_roster = getattr(db, "get_all_students_full_roster", db.get_all_students_full_roster)
get_teacher_notifications = getattr(db, "get_teacher_notifications", lambda tid, limit=50: [])
get_unread_teacher_notification_count = getattr(db, "get_unread_teacher_notification_count", lambda tid: 0)
mark_teacher_notification_read = getattr(db, "mark_teacher_notification_read", lambda nid, tid: False)
mark_all_teacher_notifications_read = getattr(db, "mark_all_teacher_notifications_read", lambda tid: 0)

apply_custom_theme()
render_sidebar_header()


def extract_syllabus_text(uploaded_file) -> str:
    data = uploaded_file.getvalue()
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("Syllabus PDFs must be 10 MB or smaller.")
    if not data.startswith(b"%PDF-"):
        raise ValueError("The uploaded syllabus is not a valid PDF file.")
    try:
        reader = PdfReader(io.BytesIO(data), strict=True)
        text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    except Exception as error:
        raise ValueError(
            "Could not read the syllabus PDF. Enter the syllabus details manually and try again."
        ) from error
    if not text:
        raise ValueError(
            "No selectable text was found in the syllabus PDF. Enter the syllabus details manually."
        )
    return text[:30000]


# Header Hero
st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <div style="display: flex; align-items: center; gap: 14px;">
        <span style="font-size: 38px;">👨‍🏫</span>
        <div>
            <h2 style="margin: 0; color: #0f172a; font-weight: 800;">Instructor & Faculty Portal</h2>
            <p style="color: #475569; font-size: 0.95rem; margin: 4px 0 0 0;">
                Manage student rosters, inspect individual learning velocities, publish programming assignments, and grade submissions.
            </p>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# -------------------------------------------------------------
# TEACHER AUTHENTICATION GATE
# -------------------------------------------------------------
if not st.session_state.get("teacher_logged_in"):
    st.markdown('<div id="auth-layout-marker"></div>', unsafe_allow_html=True)
    col_l1, col_l2, col_l3 = st.columns([1, 2.2, 1])
    with col_l2:
        st.markdown("""
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 16px; padding: 28px; box-shadow: 0 4px 14px rgba(0,0,0,0.04); margin: 20px 0;">
            <div style="text-align: center; margin-bottom: 20px;">
                <span style="font-size: 36px;">🏛️</span>
                <h3 style="margin: 8px 0 4px 0; color: #0f172a; font-weight: 800;">Educator Gateway</h3>
                <p style="color: #64748b; font-size: 0.9rem; margin: 0;">
                    Please sign in with your verified instructor credentials to access academic grading tools.
                </p>
            </div>
        </div>
        """, unsafe_allow_html=True)

        tab_t_signin, tab_t_reg = st.tabs(["🔐 Instructor Sign In", "📝 Register New Faculty"])

        # -----------------------------
        # TAB 1: TEACHER SIGN IN
        # -----------------------------
        with tab_t_signin:
            with st.form("teacher_login_form"):
                t_email = st.text_input("Educator Institutional Email", placeholder="e.g. prof.sharma@learnai.edu")
                t_password = st.text_input("Password", type="password", placeholder="Enter instructor password")
                submitted = st.form_submit_button("Sign In to Faculty Portal", use_container_width=True, type="primary")

                if submitted:
                    if not t_email or not t_password:
                        st.error("Please enter both email and password.")
                    else:
                        teacher_data = authenticate_teacher(t_email, t_password)
                        if teacher_data:
                            clear_other_role_sessions(st.session_state, "teacher")
                            st.session_state["teacher_logged_in"] = True
                            st.session_state["teacher_user"] = teacher_data
                            from utils.session_token import issue_portal_token
                            st.session_state["auth_token"] = issue_portal_token(
                                "teacher", tid=teacher_data["id"])
                            st.success(f"Welcome back, {teacher_data['name']}!")
                            st.rerun()
                        else:
                            st.error("Invalid instructor credentials. Please verify your email and password.")

            st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
            if st.button("⚡ Fast Sign In as Demo Professor (Prof. Rajesh Sharma)", use_container_width=True, type="secondary"):
                if DEMO_TEACHER_EMAIL and DEMO_TEACHER_PASSWORD:
                    teacher_data = authenticate_teacher(DEMO_TEACHER_EMAIL, DEMO_TEACHER_PASSWORD)
                    if teacher_data:
                        clear_other_role_sessions(st.session_state, "teacher")
                        st.session_state["teacher_logged_in"] = True
                        st.session_state["teacher_user"] = teacher_data
                        from utils.session_token import issue_portal_token
                        st.session_state["auth_token"] = issue_portal_token(
                            "teacher", tid=teacher_data["id"])
                        st.success("Signed in to the demo teacher account!")
                        st.rerun()
                else:
                    st.info("Demo Teacher Login is not configured.")

        # -----------------------------
        # TAB 2: REGISTER TEACHER
        # -----------------------------
        with tab_t_reg:
            with st.form("teacher_reg_form"):
                t_reg_name = st.text_input("Full Name & Title", placeholder="e.g. Dr. Ananya Sen")
                t_reg_email = st.text_input("Institutional Email", placeholder="e.g. ananya.sen@learnai.edu")
                t_reg_profession = st.text_input("Profession", placeholder="e.g. Lecturer, Researcher")
                t_reg_dept = st.text_input("Department", placeholder="e.g. Computer Science")
                t_reg_specialization = st.text_input("Subject / Specialization", placeholder="e.g. Data Analytics")
                t_reg_experience = st.number_input(
                    "Experience (years, optional)", min_value=0, max_value=60, value=0, step=1
                )
                t_reg_pw = st.text_input("Create Password", type="password", placeholder="Enter secure password")
                reg_submitted = st.form_submit_button("Register Faculty Account", use_container_width=True, type="primary")

                if reg_submitted:
                    if not t_reg_name or not t_reg_email or not t_reg_pw:
                        st.error("Please fill in all required fields.")
                    else:
                        ok, msg = register_teacher(
                            t_reg_name,
                            t_reg_email,
                            t_reg_pw,
                            t_reg_dept,
                            t_reg_profession,
                            t_reg_specialization,
                            int(t_reg_experience) if t_reg_experience else None,
                        )
                        if ok:
                            st.success(f"{msg} You may now sign in using your new credentials.")
                        else:
                            st.error(msg)

    st.stop()


# -------------------------------------------------------------
# AUTHENTICATED TEACHER DASHBOARD
# -------------------------------------------------------------
teacher = st.session_state.get("teacher_user", {})
if not isinstance(teacher, dict) or type(teacher.get("id")) is not int:
    st.session_state["_auth_bridge_clear"] = True
    st.session_state["teacher_logged_in"] = False
    st.session_state["teacher_user"] = None
    st.session_state.pop("auth_token", None)
    st.error("Your instructor session is invalid. Please sign in again.")
    st.stop()
teacher_id = teacher["id"]
teacher_name = teacher.get("name", "Instructor")
teacher_dept = teacher.get("department", "AI & Machine Learning")

# One-shot deep-link targets consumed by the grading / paper tabs below
tn_jump_assignment_id = st.session_state.pop("tn_jump_assignment_id", None)
tn_jump_paper_sub_id = st.session_state.pop("tn_jump_paper_sub_id", None)
if tn_jump_assignment_id or tn_jump_paper_sub_id:
    st.info(
        "🔔 Opening your notification — the related item is selected/expanded "
        "in the matching tab below."
    )

# Top Header Bar & Sign Out
st.markdown('<div id="topbar-marker"></div>', unsafe_allow_html=True)
col_h1, col_h2, col_h3 = st.columns([3, 1, 1])
with col_h1:
    st.markdown(f"""
    <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; padding: 12px 18px; margin: 10px 0 16px 0; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
        <div style="display: flex; align-items: center; gap: 12px;">
            <span style="font-size: 26px;">👨‍🏫</span>
            <div>
                <span style="font-weight: 800; color: #0f172a; font-size: 1rem;">{html.escape(str(teacher_name))}</span>
                        <span style="color: #4f46e5; font-size: 0.85rem; font-weight: 600; margin-left: 8px;">• Dept: {html.escape(str(teacher_dept))}</span>
            </div>
        </div>
        <span style="background: #eef2ff; color: #4338ca; border: 1px solid #c7d2fe; padding: 3px 12px; border-radius: 14px; font-size: 0.78rem; font-weight: 700;">
            🏛️ VERIFIED FACULTY SESSION
        </span>
    </div>
    """, unsafe_allow_html=True)
with col_h2:
    unread_tn = get_unread_teacher_notification_count(teacher_id)
    bell_label = f"🔔 {unread_tn}" if unread_tn else "🔔"
    if st.button(bell_label, key="tn_bell", use_container_width=True,
                 help="Notifications"):
        st.session_state["tn_panel_open"] = not st.session_state.get("tn_panel_open", False)
        st.rerun()
with col_h3:
    if st.button("🚪 Instructor Sign Out", use_container_width=True, type="secondary"):
        st.session_state["_auth_bridge_clear"] = True
        st.session_state["teacher_logged_in"] = False
        st.session_state["teacher_user"] = None
        st.session_state.pop("auth_token", None)
        st.rerun()

# Notification panel
if st.session_state.get("tn_panel_open"):
    tn_items = get_teacher_notifications(teacher_id, limit=50)
    st.markdown("""
    <div class="learnai-card" style="border-left:4px solid #059669;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
            <h4 style="margin:0;color:#0f172a;font-weight:800;">🔔 Notifications</h4>
    """, unsafe_allow_html=True)
    if tn_items and unread_tn:
        if st.button("Mark all as read", key="tn_mark_all", type="secondary"):
            mark_all_teacher_notifications_read(teacher_id)
            st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)

    if not tn_items:
        st.info("No notifications yet. New student submissions will appear here.")
    else:
        for n in tn_items:
            is_unread = not n["is_read"]
            accent = "#059669" if is_unread else "#cbd5e1"
            bg = "#ecfdf5" if is_unread else "#ffffff"
            unread_tag = ('<span class="badge badge-primary" style="margin-left:8px;">NEW</span>'
                          if is_unread else "")
            st.markdown(f"""
            <div style="background:{bg};border:1px solid {accent};border-left:4px solid {accent};
                border-radius:12px;padding:12px 16px;margin-bottom:10px;">
                <div style="font-weight:800;color:#0f172a;font-size:0.95rem;">
                    {n['title']}{unread_tag}
                </div>
                <div style="color:#475569;font-size:0.87rem;margin-top:3px;line-height:1.45;">
                    {n['message']}
                </div>
                <div style="color:#94a3b8;font-size:0.75rem;margin-top:5px;">
                    {str(n['created_at'])[:16].replace('T',' ')}
                </div>
            </div>
            """, unsafe_allow_html=True)
            act1, act2 = st.columns([3, 1])
            with act1:
                if n["assignment_id"] or n["paper_submission_id"]:
                    link_label = ("📋 Open submission" if n["assignment_id"]
                                  else "📄 Open paper submission")
                    if st.button(link_label, key=f"tn_open_{n['id']}",
                                 use_container_width=True):
                        if n["assignment_id"]:
                            st.session_state["tn_jump_assignment_id"] = n["assignment_id"]
                        if n["paper_submission_id"]:
                            st.session_state["tn_jump_paper_sub_id"] = n["paper_submission_id"]
                        mark_teacher_notification_read(n["id"], teacher_id)
                        st.session_state["tn_panel_open"] = False
                        st.rerun()
            with act2:
                if is_unread:
                    if st.button("✓", key=f"tn_check_{n['id']}",
                                 help="Mark as read", use_container_width=True):
                        mark_teacher_notification_read(n["id"], teacher_id)
                        st.rerun()
    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)

# Every teacher-facing data query is scoped to the signed-in teacher.
teacher_programs = db.get_teacher_program_permissions(teacher_id)
roster = get_all_students_full_roster(teacher_id)
assignments = get_all_assignments(teacher_id)
leaderboard = db.get_teacher_leaderboard(teacher_id, limit=15)
courses = db.get_teacher_courses(teacher_id)

total_students = len(roster)
total_assignments = len(assignments)
avg_platform_score = round(sum(s["avg_score"] for s in roster if s["avg_score"] > 0) / max(1, len([s for s in roster if s["avg_score"] > 0])), 1)

# 4 Metric KPI Cards
tk1, tk2, tk3, tk4 = st.columns(4)
with tk1:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #4f46e5;">{total_students}</div>
        <div class="metric-label">Enrolled Students</div>
    </div>
    """, unsafe_allow_html=True)

with tk2:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #059669;">{total_assignments}</div>
        <div class="metric-label">Active Assignments</div>
    </div>
    """, unsafe_allow_html=True)

with tk3:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #d97706;">{avg_platform_score}%</div>
        <div class="metric-label">Platform Quiz Average</div>
    </div>
    """, unsafe_allow_html=True)

with tk4:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #7c3aed;">{len(courses)}</div>
        <div class="metric-label">Managed Courses</div>
    </div>
    """, unsafe_allow_html=True)

st.markdown("<div style='height: 16px;'></div>", unsafe_allow_html=True)

# -------------------------------------------------------------
# 4 TEACHER WORKSPACE TABS
# -------------------------------------------------------------
tab_roster, tab_courses, tab_ai, tab_create_assign, tab_grading, tab_progress, tab_leaderboard, tab_ai_tools = st.tabs([
    "👥 Student Roster & Inspection",
    "📚 My Courses",
    "✨ AI Course Creator",
    "➕ Create & Post Assignment",
    "📝 Review & Grade Submissions",
    "📈 Course Progress",
    "🏆 Student Leaderboard & Gamification",
    "🧠 AI Tools"
])

# -------------------------------------------------------------
# TAB 1: STUDENT ROSTER & DETAILED INSPECTION
# -------------------------------------------------------------
with tab_roster:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Enrolled Student Roster</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>View all active students across AI tracks, their learning velocity, streak days, and assessment performance.</p>", unsafe_allow_html=True)

    # Student Overview Table
    roster_rows = []
    for s in roster:
        roster_rows.append({
            "Avatar": s.get("avatar", "🎓"),
            "Student Name": s["name"],
            "Email": s["email"],
            "Goal Track": s.get("goal", "AI"),
            "Level": s.get("skill_level", "Beginner"),
            "Streak 🔥": f"{s.get('streak_days', 0)} Days",
            "Total XP ⚡": f"{s.get('xp_points', 0)} XP",
            "Quiz Avg 🧠": f"{s.get('avg_score', 0)}%",
            "Submissions 📝": s.get("submission_count", 0)
        })
    if roster_rows:
        st.dataframe(roster_rows, use_container_width=True)
    else:
        st.info("Students appear here after enrolling in one of your managed courses.")

    st.markdown("<hr style='margin: 20px 0; border: none; border-top: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
    st.markdown("<h5 style='color: #0f172a; font-weight: 700;'>🔍 Deep-Dive Student Inspector</h5>", unsafe_allow_html=True)
    if roster:
        student_names = [f"{s['name']} ({s['email']})" for s in roster]
        inspect_idx = st.selectbox(
            "Select Student to Inspect:",
            range(len(roster)),
            format_func=lambda i: student_names[i],
        )
        inspected = roster[inspect_idx]
        scoped_progress = [
            item for item in db.get_teacher_course_progress(teacher_id)
            if item["student_id"] == inspected["id"]
        ]
        if not scoped_progress:
            st.info("No topic-based progress is recorded in your managed courses yet.")
        for item in scoped_progress:
            st.markdown(
                f"**{html.escape(item['student_name'])} · "
                f"{html.escape(str(item['course_id']))}**"
            )
            st.caption(
                f"Course completion: {item['progress_pct']}% · "
                f"Topics: {item['completed_topics']}/{item['total_topics']} · "
                f"Quiz average: {item['average_quiz_pct']}%"
            )
            st.progress(max(0, min(100, item["progress_pct"])) / 100)
    else:
        st.info("Your managed courses do not have any enrolled students yet.")

    st.markdown("<hr style='margin: 20px 0; border: none; border-top: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
    st.markdown("<h5 style='color: #0f172a; font-weight: 700;'>🧑‍🏫 Faculty-wise Student Visibility</h5>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Students enrolled in your managed courses grouped by their selected faculty (academic program). Counts update automatically as students enroll. Contact details are not shown here.</p>", unsafe_allow_html=True)

    faculty_summary = db.get_teacher_faculty_student_summary(teacher_id)
    if not faculty_summary["students"]:
        st.info("No enrolled students in your managed courses yet.")
    else:
        st.markdown('<div id="teacher-fac-marker"></div>', unsafe_allow_html=True)
        fac_cols = st.columns(min(4, max(1, len(faculty_summary["faculty_counts"]))))
        for idx, fc in enumerate(faculty_summary["faculty_counts"]):
            with fac_cols[idx % len(fac_cols)]:
                st.markdown(f"""
                <div class="metric-box">
                    <div class="metric-num" style="color: #059669;">{fc['students']}</div>
                    <div class="metric-label">{html.escape(str(fc['faculty']))}</div>
                </div>
                """, unsafe_allow_html=True)

        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
        st.markdown("<b style='color: #0f172a;'>Subject-wise enrollment</b>", unsafe_allow_html=True)
        course_rows = [
            {
                "Course": c["title"],
                "Type": c["course_type"],
                "Category": c["category"] or "—",
                "Enrolled Students": c["students"],
            }
            for c in faculty_summary["course_counts"]
        ]
        st.dataframe(course_rows, use_container_width=True, hide_index=True)

        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
        st.markdown("<b style='color: #0f172a;'>Students by faculty</b>", unsafe_allow_html=True)
        student_rows = [
            {
                "Avatar": s["avatar"],
                "Student Name": s["name"],
                "Faculty": s["faculty"],
                "Courses": s["courses"],
                "Avg Progress": f"{s['avg_progress_pct']}%",
                "Submissions": s["submission_count"],
            }
            for s in faculty_summary["students"]
        ]
        st.dataframe(student_rows, use_container_width=True, hide_index=True)

    # ---------------- Institution-wide Student Directory ----------------
    st.markdown("<hr style='margin: 24px 0; border: none; border-top: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
    st.markdown("<h4 style='color: #0f172a; font-weight: 700;'>🏛️ Institution-wide Student Directory</h4>", unsafe_allow_html=True)
    st.caption(
        "All registered students across every faculty. Names and faculty only — "
        "no emails or private records. Course management permissions are unchanged."
    )
    overview = db.get_teacher_institution_student_overview(teacher_id)
    st.markdown('<div id="teacher-metrics3-marker"></div>', unsafe_allow_html=True)
    m_total, m_fac, m_subj = st.columns(3)
    m_total.metric("Total Registered Students", overview["total_students"])
    m_fac.metric("Faculties Represented", len(overview["faculty_counts"]))
    m_subj.metric("Courses with Enrollments", sum(1 for s in overview["subject_counts"] if s["students"] > 0))

    if overview["subject_counts"]:
        st.markdown("**Subject-wise Enrollment Counts**")
        st.dataframe(
            [{"Subject / Course": s["title"], "Type": s["course_type"], "Students": s["students"]} for s in overview["subject_counts"]],
            use_container_width=True, hide_index=True,
        )

    st.markdown("**Faculty-wise Student Directory**")
    by_faculty = {}
    for s in overview["students"]:
        by_faculty.setdefault(s["faculty"], []).append(s)

    faculty_options = [p["name"] for p in overview.get("programs", [])]
    for extra in ("General / Not specified", "External Learner"):
        faculty_options.append(extra)
    known_faculties = set(faculty_options)
    for faculty in sorted(by_faculty):
        if faculty not in known_faculties:
            faculty_options.append(faculty)

    def _faculty_count(label):
        code = next((p["code"] for p in overview.get("programs", []) if p["name"] == label), label)
        members = by_faculty.get(code, by_faculty.get(label, []))
        return len(members), members

    faculty_labels = [f"{name} ({_faculty_count(name)[0]})" for name in faculty_options]
    if "inst_dir_faculty" not in st.session_state or st.session_state["inst_dir_faculty"] not in faculty_labels:
        st.session_state["inst_dir_faculty"] = faculty_labels[0] if faculty_labels else None

    selected_label = st.radio(
        "Select a faculty to view its students",
        faculty_labels,
        horizontal=True,
        key="inst_dir_faculty_radio",
        label_visibility="collapsed",
    )
    st.session_state["inst_dir_faculty"] = selected_label

    if selected_label:
        sel_name = selected_label.rsplit(" (", 1)[0]
        count, members = _faculty_count(sel_name)
        st.markdown(f"**{sel_name} — {count} student{'s' if count != 1 else ''}**")
        if members:
            st.markdown('<div id="teacher-names-marker"></div>', unsafe_allow_html=True)
            name_cols = st.columns(3)
            for idx, s in enumerate(members):
                name_cols[idx % 3].markdown(f"🎓 {s['name']}")
        else:
            st.caption("No registered students in this faculty yet.")

# -------------------------------------------------------------
# COURSE MANAGEMENT: MANUAL AUTHORING, CONTENT, QUIZZES, PUBLISHING
# -------------------------------------------------------------
with tab_courses:
    st.markdown("### Create a course draft")
    if not teacher_programs:
        st.info(
            "No academic programs are assigned to your account. You may create skill "
            "courses; ask an allowlisted administrator to assign programs for academic courses."
        )
    course_types = ["skill"] + (["academic"] if teacher_programs else [])
    with st.form("manual_course_form", clear_on_submit=True):
        course_type = st.selectbox(
            "Course type", course_types,
            format_func=lambda value: "Academic program course" if value == "academic" else "Skill-based course",
        )
        course_title = st.text_input("Course name")
        course_description = st.text_area("Course description", height=100)
        objective_text = st.text_area("Learning objectives", placeholder="One objective per line")
        course_level = st.selectbox("Course level", ["Beginner", "Intermediate", "Advanced"])
        course_duration = st.text_input("Duration", value="Self-paced")
        course_icon = st.text_input("Course icon", value="📚", max_chars=16)
        program_code = None
        academic_year = None
        semester_or_year = None
        skill_track = None
        if course_type == "academic":
            program_code = st.selectbox("Program", teacher_programs)
            academic_year = st.text_input("Academic session", placeholder="e.g. 2026-27")
            semester_or_year = st.text_input("Semester", placeholder="e.g. Semester 1")
        else:
            skill_track = st.selectbox(
                "Skill track",
                ["Python", "Java", "Machine Learning", "Data Analytics", "Other"],
            )
            if skill_track == "Other":
                skill_track = st.text_input("Skill track name")
        completion_required = st.number_input(
            "Required topic completion (%)", min_value=1, max_value=100, value=100
        )
        quiz_required = st.number_input(
            "Required quiz pass percentage (0 disables quiz criteria)",
            min_value=0,
            max_value=100,
            value=0,
        )
        create_course_submit = st.form_submit_button("Create course draft", type="primary")
    if create_course_submit:
        try:
            new_course_id = db.create_teacher_course(
                teacher_id,
                course_title,
                course_description,
                course_type,
                level=course_level,
                duration=course_duration,
                program_code=program_code,
                academic_year=academic_year,
                semester_or_year=semester_or_year,
                skill_track=skill_track,
                icon=course_icon,
                learning_objectives=objective_text,
                completion_pct_required=int(completion_required),
                quiz_pass_pct_required=int(quiz_required),
            )
        except (ValueError, PermissionError, sqlite3.Error) as error:
            st.error(str(error))
        else:
            st.success(f"Draft course #{new_course_id} created. Add chapters and topics before publishing.")
            st.rerun()

    st.markdown("---")
    st.markdown("### My courses")
    editable_courses = [
        item for item in courses if item.get("course_type") != "legacy"
    ]
    if not editable_courses:
        if courses:
            st.info(
                "Your Admin-granted legacy courses are available for their "
                "enrollments and assignments; legacy course content is read-only."
            )
        else:
            st.info("You have not created or managed any courses yet.")
    else:
        managed_by_id = {item["id"]: item for item in editable_courses}
        if st.session_state.get("managed_course_id") not in managed_by_id:
            st.session_state.pop("managed_course_id", None)
        selected_course_id = st.selectbox(
            "Select a course to manage",
            list(managed_by_id),
            format_func=lambda value: (
                f"{managed_by_id[value]['title']} · "
                f"{managed_by_id[value]['publication_status'].title()}"
            ),
            key="managed_course_id",
        )
        selected_course = managed_by_id[selected_course_id]
        with st.form(f"course_details_{selected_course_id}"):
            edited_title = st.text_input("Course name", value=selected_course["title"])
            edited_description = st.text_area(
                "Description", value=selected_course["description"], height=100
            )
            edited_objectives = st.text_area(
                "Learning objectives",
                value=selected_course.get("learning_objectives", ""),
            )
            detail_a, detail_b = st.columns(2)
            with detail_a:
                edited_level = st.text_input("Level", value=selected_course["level"])
                edited_duration = st.text_input("Duration", value=selected_course["duration"])
            with detail_b:
                edited_icon = st.text_input("Icon", value=selected_course["icon"])
                edited_category = st.text_input("Category", value=selected_course["category"])
            edited_completion = st.number_input(
                "Completion criterion (%)",
                min_value=1,
                max_value=100,
                value=int(selected_course["completion_pct_required"]),
            )
            edited_quiz = st.number_input(
                "Quiz pass criterion (%)",
                min_value=0,
                max_value=100,
                value=int(selected_course["quiz_pass_pct_required"]),
            )
            if selected_course["course_type"] == "academic":
                academic_program = selected_course["program_code"]
                academic_session = selected_course["academic_year"]
                academic_semester = selected_course["semester_or_year"]
                category_value = "Academic"
                track_value = None
            else:
                academic_program = academic_session = academic_semester = None
                category_value = edited_category
                track_value = selected_course["skill_track"]
            save_course_details = st.form_submit_button("Save course details")
        if save_course_details:
            try:
                db.update_teacher_course(
                    teacher_id,
                    selected_course_id,
                    edited_title,
                    edited_description,
                    selected_course["course_type"],
                    category=category_value,
                    level=edited_level,
                    duration=edited_duration,
                    program_code=academic_program,
                    academic_year=academic_session,
                    semester_or_year=academic_semester,
                    skill_track=track_value,
                    icon=edited_icon,
                    learning_objectives=edited_objectives,
                    completion_pct_required=int(edited_completion),
                    quiz_pass_pct_required=int(edited_quiz),
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Course details saved.")
                st.rerun()

        action_col1, action_col2 = st.columns(2)
        with action_col1:
            if selected_course["publication_status"] == "draft":
                if st.button("Publish reviewed course", key=f"publish_{selected_course_id}", type="primary"):
                    try:
                        db.publish_teacher_course(teacher_id, selected_course_id)
                    except (ValueError, PermissionError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.success("Course published to eligible students.")
                        st.rerun()
            else:
                if st.button("Return course to draft", key=f"unpublish_{selected_course_id}"):
                    try:
                        db.unpublish_teacher_course(teacher_id, selected_course_id)
                    except (ValueError, PermissionError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.success("Course is no longer listed to new students.")
                        st.rerun()
        with action_col2:
            archive_label = "Restore course" if not selected_course["is_active"] else "Archive course"
            if st.button(archive_label, key=f"archive_{selected_course_id}"):
                try:
                    db.set_teacher_course_active(
                        teacher_id, selected_course_id, not selected_course["is_active"]
                    )
                except (ValueError, PermissionError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.success("Course availability updated.")
                    st.rerun()

        st.markdown("#### Chapters and topics")
        with st.form(f"new_chapter_{selected_course_id}", clear_on_submit=True):
            chapter_title = st.text_input("New chapter title")
            chapter_description = st.text_area("Chapter description")
            chapter_objectives = st.text_area("Chapter learning objectives")
            add_chapter = st.form_submit_button("Add chapter")
        if add_chapter:
            try:
                db.create_course_chapter(
                    teacher_id, selected_course_id, chapter_title,
                    chapter_description, chapter_objectives,
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Chapter added.")
                st.rerun()

        outline = db.get_course_outline(selected_course_id, teacher_id=teacher_id)
        if not outline:
            st.info("Add a chapter and topic with detailed notes before publishing.")
        active_chapters = [chapter for chapter in outline if chapter["is_active"]]
        for chapter in outline:
            chapter_status = "" if chapter["is_active"] else " · archived"
            with st.expander(f"Chapter: {chapter['title']}{chapter_status}"):
                with st.form(f"edit_chapter_{chapter['id']}"):
                    ch_title = st.text_input("Chapter title", value=chapter["title"])
                    ch_desc = st.text_area("Description", value=chapter["description"])
                    ch_objectives = st.text_area(
                        "Learning objectives", value=chapter["learning_objectives"]
                    )
                    edit_chapter = st.form_submit_button("Save chapter")
                if edit_chapter:
                    try:
                        db.update_course_chapter(
                            teacher_id, chapter["id"], ch_title, ch_desc, ch_objectives
                        )
                    except (ValueError, PermissionError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.success("Chapter updated.")
                        st.rerun()

                if chapter["is_active"]:
                    move_left, move_right, archive_ch = st.columns(3)
                    chapter_ids = [item["id"] for item in active_chapters]
                    chapter_index = chapter_ids.index(chapter["id"])
                    if move_left.button(
                        "Move chapter up", key=f"chapter_up_{chapter['id']}",
                        disabled=chapter_index == 0,
                    ):
                        chapter_ids[chapter_index - 1], chapter_ids[chapter_index] = (
                            chapter_ids[chapter_index], chapter_ids[chapter_index - 1]
                        )
                        db.reorder_course_chapters(teacher_id, selected_course_id, chapter_ids)
                        st.rerun()
                    if move_right.button(
                        "Move chapter down", key=f"chapter_down_{chapter['id']}",
                        disabled=chapter_index == len(chapter_ids) - 1,
                    ):
                        chapter_ids[chapter_index], chapter_ids[chapter_index + 1] = (
                            chapter_ids[chapter_index + 1], chapter_ids[chapter_index]
                        )
                        db.reorder_course_chapters(teacher_id, selected_course_id, chapter_ids)
                        st.rerun()
                    if archive_ch.button("Archive chapter", key=f"chapter_archive_{chapter['id']}"):
                        db.delete_course_chapter(teacher_id, chapter["id"])
                        st.rerun()

                    with st.form(f"new_topic_{chapter['id']}", clear_on_submit=True):
                        topic_title = st.text_input("New topic title")
                        topic_description = st.text_area("Topic description")
                        topic_objectives = st.text_area("Topic learning objectives")
                        topic_notes = st.text_area("Detailed notes", height=140)
                        topic_concepts = st.text_area("Important concepts")
                        add_topic = st.form_submit_button("Add topic")
                    if add_topic:
                        try:
                            db.create_course_topic(
                                teacher_id, chapter["id"], topic_title, topic_description,
                                topic_objectives, topic_notes, topic_concepts,
                            )
                        except (ValueError, PermissionError, sqlite3.Error) as error:
                            st.error(str(error))
                        else:
                            st.success("Topic added.")
                            st.rerun()

                for topic in chapter["topics"]:
                    topic_status = "" if topic["is_active"] else " · archived"
                    st.markdown(f"##### {topic['title']}{topic_status}")
                    if topic["is_active"]:
                        with st.form(f"edit_topic_{topic['id']}"):
                            edited_topic_title = st.text_input(
                                "Topic title", value=topic["title"]
                            )
                            edited_topic_description = st.text_area(
                                "Topic description", value=topic["description"]
                            )
                            edited_topic_objectives = st.text_area(
                                "Topic objectives", value=topic["learning_objectives"]
                            )
                            edited_topic_notes = st.text_area(
                                "Detailed notes", value=topic["notes"], height=140
                            )
                            edited_concepts = st.text_area(
                                "Important concepts", value=topic["important_concepts"]
                            )
                            save_topic = st.form_submit_button("Save topic content")
                        if save_topic:
                            try:
                                db.update_course_topic(
                                    teacher_id, topic["id"], edited_topic_title,
                                    edited_topic_description, edited_topic_objectives,
                                    edited_topic_notes, edited_concepts,
                                )
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Topic updated.")
                                st.rerun()
                        if st.button("Archive topic", key=f"topic_archive_{topic['id']}"):
                            db.delete_course_topic(teacher_id, topic["id"])
                            st.rerun()

                        with st.form(f"resource_form_{topic['id']}", clear_on_submit=True):
                            resource_type = st.selectbox(
                                "Resource type", ["link", "video", "document"]
                            )
                            resource_category = st.selectbox(
                                "Resource category",
                                ["Notes", "Videos", "Examples", "Exercises"],
                            )
                            resource_title = st.text_input("Resource title")
                            resource_url = st.text_input("HTTPS URL (for links/videos)")
                            uploaded_resource = st.file_uploader(
                                "PDF or plain-text learning document",
                                type=["pdf", "txt"],
                                key=f"resource_upload_{topic['id']}",
                            )
                            add_resource = st.form_submit_button("Add learning resource")
                        if add_resource:
                            try:
                                if resource_type == "document":
                                    if uploaded_resource is None:
                                        raise ValueError("Choose a PDF or text document to upload.")
                                    resource_bytes = uploaded_resource.getvalue()
                                    mime_type = uploaded_resource.type
                                    if uploaded_resource.name.casefold().endswith(".pdf") and not resource_bytes.startswith(b"%PDF-"):
                                        raise ValueError("The uploaded file is not a valid PDF.")
                                    db.save_topic_resource(
                                        teacher_id, topic["id"], resource_type, resource_title,
                                        original_filename=uploaded_resource.name,
                                        mime_type=mime_type, content=resource_bytes,
                                        category=resource_category.lower(),
                                    )
                                else:
                                    db.save_topic_resource(
                                        teacher_id, topic["id"], resource_type,
                                        resource_title, url=resource_url,
                                        category=resource_category.lower(),
                                    )
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Learning resource saved.")
                                st.rerun()
                        for resource in topic["resources"]:
                            st.caption(f"{resource['type'].title()}: {resource['title']}")
                            if resource["type"] in {"link", "video"} and resource["url"]:
                                st.link_button("Open resource", resource["url"])
                            elif resource["type"] == "document" and resource["content"]:
                                st.download_button(
                                    "Download document",
                                    resource["content"],
                                    file_name=resource["filename"] or "learning-resource",
                                    mime=resource["mime_type"] or "application/octet-stream",
                                    key=f"download_teacher_{resource['id']}",
                                )
                            elif resource.get("content_text"):
                                st.write(resource["content_text"])
                            if st.button("Remove resource", key=f"resource_delete_{resource['id']}"):
                                db.delete_topic_resource(teacher_id, resource["id"])
                                st.rerun()

                        quiz = db.get_topic_quiz_for_teacher(teacher_id, topic["id"])
                        with st.form(f"quiz_form_{topic['id']}"):
                            quiz_title = st.text_input(
                                "Topic quiz title",
                                value=quiz["title"] if quiz else f"{topic['title']} Quiz",
                            )
                            quiz_passing = st.number_input(
                                "Passing percentage",
                                min_value=1,
                                max_value=100,
                                value=quiz["passing_pct"] if quiz else 70,
                            )
                            quiz_time = st.number_input(
                                "Time limit in minutes (0 means untimed)",
                                min_value=0,
                                max_value=240,
                                value=quiz["time_limit_minutes"] or 0 if quiz else 0,
                            )
                            quiz_json = st.text_area(
                                "Questions JSON (edit to add, change, or remove questions)",
                                value=json.dumps(quiz["questions"], indent=2) if quiz else json.dumps(
                                    [{
                                        "prompt": "",
                                        "options": [
                                            {"id": "A", "text": ""},
                                            {"id": "B", "text": ""},
                                        ],
                                        "correct_answer": "A",
                                        "explanation": "",
                                        "marks": 1,
                                    }],
                                    indent=2,
                                ),
                                height=220,
                            )
                            save_quiz = st.form_submit_button("Save topic quiz")
                        if save_quiz:
                            try:
                                questions = json.loads(quiz_json)
                                db.save_topic_quiz(
                                    teacher_id, topic["id"], quiz_title, questions,
                                    int(quiz_passing), int(quiz_time) or None,
                                )
                            except (ValueError, PermissionError, sqlite3.Error, json.JSONDecodeError) as error:
                                st.error(f"Could not save quiz: {error}")
                            else:
                                st.success("Quiz saved. Students see it after course publication.")
                                st.rerun()
                        if quiz:
                            quiz_action = "Disable quiz" if quiz["is_active"] else "Enable quiz"
                            if st.button(quiz_action, key=f"quiz_toggle_{topic['id']}"):
                                db.set_topic_quiz_active(
                                    teacher_id, topic["id"], not quiz["is_active"]
                                )
                                st.rerun()
                    else:
                        st.caption("Archived topic retained for historical progress and quiz attempts.")

        with st.expander("Preview student course"):
            st.markdown(f"**{selected_course['title']}**")
            st.write(selected_course["description"])
            for chapter in db.get_course_outline(selected_course_id, teacher_id=teacher_id):
                if chapter["is_active"]:
                    st.markdown(f"**{chapter['title']}**")
                    for topic in chapter["topics"]:
                        if topic["is_active"]:
                            st.write(f"- {topic['title']}")
                            if topic["notes"]:
                                st.markdown(topic["notes"])


# -------------------------------------------------------------
# AI COURSE CREATOR: GENERATE, REVIEW, SAVE ONLY AS DRAFT
# -------------------------------------------------------------
with tab_ai:
    st.markdown("### Generate a structured course draft")
    st.caption(
        "AI output is never published automatically. Review and edit the JSON draft, "
        "then save it. A teacher must separately publish the course from My Courses."
    )
    if not teacher_programs:
        st.info(
            "Academic AI courses require an administrator-assigned program. "
            "You can still create an AI-generated skill course."
        )
    ai_course_type = st.selectbox(
        "AI course type",
        ["skill"] + (["academic"] if teacher_programs else []),
        format_func=lambda value: (
            "Skill-based course" if value == "skill" else "Academic program course"
        ),
        key="ai_course_type",
    )
    ai_skill_track = None
    if ai_course_type == "skill":
        skill_track_choice = st.selectbox(
            "Skill track",
            [
                "Python",
                "Java",
                "Machine Learning",
                "Deep Learning",
                "Generative AI",
                "Data Analytics",
                "Other",
            ],
            key="ai_skill_track_choice",
        )
        ai_skill_track = (
            st.text_input("Skill track name", key="ai_custom_skill_track")
            if skill_track_choice == "Other"
            else skill_track_choice
        )
    with st.form("ai_course_generation_form"):
        ai_program = None
        ai_session = None
        ai_semester = None
        if ai_course_type == "academic":
            ai_program = st.selectbox("Program", teacher_programs)
            ai_session = st.text_input(
                "Academic session", placeholder="e.g. 2026-27"
            )
            ai_semester = st.text_input(
                "Semester", placeholder="e.g. Semester 1"
            )
        ai_title = st.text_input("Course name")
        ai_description = st.text_area("Course description")
        ai_level = st.selectbox("Course level", ["Beginner", "Intermediate", "Advanced"])
        ai_duration = st.text_input("Course duration", value="Self-paced")
        syllabus_details = st.text_area("Subject / syllabus details", height=140)
        syllabus_pdf = st.file_uploader("Optional syllabus PDF", type=["pdf"])
        generate_ai = st.form_submit_button(
            "Generate editable draft", type="primary"
        )
    if generate_ai:
        syllabus_text = syllabus_details.strip()
        if not ai_title.strip():
            st.error("Enter a course name.")
        elif ai_course_type == "skill" and not (ai_skill_track or "").strip():
            st.error("Enter a skill track name.")
        elif ai_course_type == "academic" and (
            not ai_session.strip() or not ai_semester.strip()
        ):
            st.error("Enter the academic session and semester.")
        else:
            try:
                if syllabus_pdf is not None:
                    extracted_text = extract_syllabus_text(syllabus_pdf)
                    syllabus_text = "\n\n".join(value for value in (syllabus_text, extracted_text) if value)
                if not syllabus_text:
                    raise ValueError("Enter syllabus details or upload a text-based PDF.")
                generation_progress = st.progress(
                    0, text="Preparing course outline..."
                )

                def show_generation_progress(message: str, completed: int, total: int):
                    fraction = completed / total if total else 0
                    generation_progress.progress(
                        fraction,
                        text=message,
                    )

                with st.spinner("Generating a structured course draft..."):
                    generated = generate_course_outline(
                        ai_course_type, ai_program, ai_skill_track, ai_title,
                        ai_session, ai_semester,
                        ai_description, ai_level, ai_duration, syllabus_text,
                        progress_callback=show_generation_progress,
                    )
                generation_progress.empty()
                st.session_state["ai_course_draft"] = {
                    "teacher_id": teacher_id,
                    "course_type": ai_course_type,
                    "program": ai_program,
                    "skill_track": ai_skill_track,
                    "title": ai_title.strip(),
                    "session": ai_session.strip() if ai_session else None,
                    "semester": ai_semester.strip() if ai_semester else None,
                    "level": ai_level,
                    "duration": ai_duration.strip(),
                    "description": str(generated.get("description") or ai_description).strip(),
                    "learning_objectives": generated.get("learning_objectives", []),
                    "chapters": generated["chapters"],
                    "final_project": generated["final_project"],
                }
            except (ValueError, RuntimeError) as error:
                if "generation_progress" in locals():
                    generation_progress.empty()
                st.error(str(error))
            else:
                st.success("Draft generated. Review and edit every section before saving.")
    draft = st.session_state.get("ai_course_draft")
    if draft and draft.get("teacher_id") == teacher_id:
        draft_context = draft.get("program") or draft.get("skill_track") or "Skill course"
        academic_period = (
            f" · {draft['session']} · {draft['semester']}"
            if draft.get("session") and draft.get("semester")
            else ""
        )
        st.markdown(
            f"#### Review: {draft['title']} · {draft_context}{academic_period}"
        )
        draft_json = st.text_area(
            "Editable course draft JSON",
            value=json.dumps({
                "overview": draft["description"],
                "description": draft["description"],
                "learning_objectives": draft["learning_objectives"],
                "final_project": draft["final_project"],
                "chapters": draft["chapters"],
            }, indent=2, ensure_ascii=False),
            height=460,
            key="ai_course_draft_json",
        )
        if st.button("Save reviewed AI course as draft", type="primary"):
            try:
                reviewed = validate_course_outline(
                    json.loads(draft_json),
                    draft.get("skill_track"),
                    draft.get("title"),
                )
                objectives = reviewed.get("learning_objectives", [])
                if isinstance(objectives, list):
                    objectives = "\n".join(str(item).strip() for item in objectives if str(item).strip())
                if not isinstance(objectives, str):
                    raise ValueError("Learning objectives must be text or a list of text.")
                new_course_id = db.create_teacher_course_with_outline(
                    teacher_id,
                    draft["title"],
                    str(reviewed.get("description") or reviewed.get("overview") or "").strip(),
                    draft["course_type"],
                    prepare_outline_for_storage(reviewed),
                    level=draft["level"],
                    duration=draft["duration"],
                    program_code=draft.get("program"),
                    academic_year=draft["session"],
                    semester_or_year=draft["semester"],
                    skill_track=draft.get("skill_track"),
                    learning_objectives=objectives,
                )
            except (json.JSONDecodeError, ValueError, PermissionError, sqlite3.Error) as error:
                st.error(f"Could not save course draft: {error}")
            else:
                st.success(f"AI course #{new_course_id} saved as a draft. It is not published.")
                st.session_state.pop("ai_course_draft", None)
                st.session_state.pop("ai_course_draft_json", None)
                st.rerun()


# -------------------------------------------------------------
# TAB: CREATE & POST ASSIGNMENT
# -------------------------------------------------------------
with tab_create_assign:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Publish New Programming Assignment</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Assignments will appear immediately in the student workspace with starter code and XP point rewards.</p>", unsafe_allow_html=True)
    assignment_courses_by_id = {
        item["id"]: item
        for item in courses
        if item.get("is_active")
        and item.get("publication_status") == "published"
    }
    assignment_courses = list(assignment_courses_by_id.values())
    if not assignment_courses:
        if not courses:
            st.info(
                "You do not currently manage any courses. Open the **AI Course Creator** "
                "tab to create a skill-course draft, or **My Courses** to create one manually. "
                "Academic courses require an administrator-assigned program."
            )
        else:
            st.info(
                "Assignment creation requires an active, published course. Open "
                "**My Courses** to complete and publish a draft course, or restore "
                "an archived course before publishing it."
            )
    else:
        course_options = {
            item["id"]: f"{item['icon']} {item['title']}"
            for item in assignment_courses
        }
        if st.session_state.get("assignment_course_id") not in course_options:
            st.session_state.pop("assignment_course_id", None)
        selected_course_id = st.selectbox(
            "Associated course",
            list(course_options),
            format_func=lambda value: course_options[value],
            key="assignment_course_id",
        )
        selected_assignment_course = assignment_courses_by_id[selected_course_id]
        if selected_assignment_course.get("course_type") == "legacy":
            selected_outline = []
        else:
            selected_outline = db.get_course_outline(
                selected_course_id, teacher_id=teacher_id
            )
        topic_options = {None: "Entire course"}
        topic_options.update({
            topic["id"]: f"{chapter['title']} · {topic['title']}"
            for chapter in selected_outline if chapter["is_active"]
            for topic in chapter["topics"] if topic["is_active"]
        })
        audience_mode = st.radio(
            "Send assignment to",
            ["all_enrolled", "specific_students"],
            format_func=lambda mode: (
                "All enrolled students"
                if mode == "all_enrolled"
                else "Specific students only"
            ),
            key=f"assignment_audience_{selected_course_id}",
            horizontal=True,
        )
        target_student_ids = []
        if audience_mode == "specific_students":
            try:
                course_students = db.get_course_enrolled_students(
                    teacher_id, selected_course_id
                )
            except (PermissionError, sqlite3.Error) as error:
                st.error(f"Could not load enrolled students: {error}")
                course_students = []
            if not course_students:
                st.warning(
                    "No students are enrolled in this course yet. "
                    "Students must enroll before they can receive assignments."
                )
            else:
                student_options = {
                    s["student_id"]: f"{s['student_name']} ({s['student_email']})"
                    for s in course_students
                }
                target_student_ids = st.multiselect(
                    "Select the students who will receive this assignment",
                    list(student_options),
                    format_func=lambda value: student_options[value],
                    key=f"assignment_targets_{selected_course_id}",
                )
                if not target_student_ids:
                    st.caption("Choose at least one student, or switch back to \"All enrolled students\".")
        with st.form("create_assignment_form", clear_on_submit=True):
            selected_topic_id = st.selectbox(
                "Assignment scope",
                list(topic_options),
                format_func=lambda value: topic_options[value],
            )
            col_as1, col_as2 = st.columns(2)
            with col_as1:
                assign_title = st.text_input(
                    "Assignment title",
                    placeholder="e.g. Analyze a sample dataset",
                )
                due_date_val = st.date_input("Submission due date", value=date.today())
            with col_as2:
                max_xp_val = st.number_input(
                    "Maximum XP reward", min_value=1, max_value=500, value=100, step=5
                )
                assign_desc = st.text_area(
                    "Brief description", height=110,
                    placeholder="One-paragraph summary shown to students."
                )
            problem_statement_val = st.text_area(
                "Problem statement",
                height=120,
                placeholder="Full problem description students must solve.",
            )
            col_as3, col_as4 = st.columns(2)
            with col_as3:
                detailed_instructions_val = st.text_area(
                    "Detailed instructions", height=120,
                    placeholder="Step-by-step guidance (optional).",
                )
                requirements_val = st.text_area(
                    "Requirements", height=120,
                    placeholder="Libraries, constraints, deliverables (optional).",
                )
            with col_as4:
                input_dataset_val = st.text_area(
                    "Input dataset / sample data", height=120,
                    placeholder="Data the student will work with (optional).",
                )
                expected_output_val = st.text_area(
                    "Expected output", height=120,
                    placeholder="What a correct solution should produce.",
                )
            col_as5, col_as6 = st.columns(2)
            with col_as5:
                language_val = st.selectbox(
                    "Programming language",
                    ["Python", "Java", "C", "C++", "JavaScript"],
                )
            with col_as6:
                max_marks_val = st.number_input(
                    "Maximum marks", min_value=1, max_value=500, value=100, step=5
                )
            starter_code_val = st.text_area(
                "Starter code (optional)",
                value="",
                height=120,
            )
            submit_assign_btn = st.form_submit_button(
                "Publish assignment", use_container_width=True, type="primary"
            )
        if submit_assign_btn:
            if audience_mode == "specific_students" and not target_student_ids:
                st.error(
                    "You chose \"Specific students only\" but selected no students. "
                    "Pick at least one student or switch to \"All enrolled students\"."
                )
            else:
                try:
                    new_id = create_assignment(
                        teacher_id,
                        selected_course_id,
                        assign_title,
                        assign_desc,
                        starter_code_val,
                        str(due_date_val),
                        int(max_xp_val),
                        selected_topic_id,
                        problem_statement=problem_statement_val,
                        detailed_instructions=detailed_instructions_val,
                        requirements=requirements_val,
                        input_dataset=input_dataset_val,
                        expected_output=expected_output_val,
                        programming_language=language_val,
                        max_marks=int(max_marks_val),
                        target_student_ids=target_student_ids or None,
                    )
                except (ValueError, PermissionError, sqlite3.Error, TypeError) as error:
                    st.error(str(error))
                else:
                    audience_note = (
                        f"to {len(target_student_ids)} selected student(s)"
                        if target_student_ids
                        else "to all enrolled students"
                    )
                    st.success(f"Assignment #{new_id} published {audience_note}.")
                    st.rerun()

    st.markdown("<h5 style='color: #0f172a; font-weight: 700; margin-top: 24px;'>Active Published Assignments:</h5>", unsafe_allow_html=True)
    for a in assignments:
        st.markdown(f"""
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; margin-bottom: 12px; box-shadow: 0 1px 4px rgba(0,0,0,0.02);">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                <b style="color: #0f172a; font-size: 1.05rem;">📝 {html.escape(a['title'])}</b>
                <span style="background: #eef2ff; color: #4338ca; border: 1px solid #c7d2fe; padding: 2px 10px; border-radius: 10px; font-size: 0.8rem; font-weight: 700;">
                    Reward: +{a['max_xp']} XP • Due: {html.escape(str(a['due_date']))}
                </span>
            </div>
            <div style="color: #475569; font-size: 0.88rem; margin-bottom: 6px;">{html.escape(a['description'])}</div>
            <div style="font-size: 0.8rem; color: #64748b;">Course: <b>{html.escape(a.get('course_title') or 'Course')}</b> • Published by: <b>{html.escape(a.get('teacher_name') or 'Faculty')}</b></div>
        </div>
        """, unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB 3: REVIEW & GRADE SUBMISSIONS
# -------------------------------------------------------------
with tab_grading:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Student Submission Evaluation</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Review submissions for your courses, award XP points, and leave written feedback.</p>", unsafe_allow_html=True)

    if not assignments:
        st.info("No assignments created yet.")
    else:
        assign_dict = {a["id"]: f"Assignment #{a['id']}: {a['title']} (Max XP: {a['max_xp']})" for a in assignments}
        if tn_jump_assignment_id in assign_dict:
            st.session_state["grading_assign_select"] = tn_jump_assignment_id
        chosen_assign_id = st.selectbox("Select Assignment to Review Submissions:", list(assign_dict.keys()), format_func=lambda x: assign_dict[x], key="grading_assign_select")

        assignment_max_xp = next(
            item["max_xp"] for item in assignments if item["id"] == chosen_assign_id
        )

        # ---------- AI EVALUATION: RUBRIC ----------
        try:
            rubric_items = db.get_assignment_rubric(chosen_assign_id, teacher_id)
        except (PermissionError, sqlite3.Error) as error:
            st.error(str(error))
            rubric_items = []

        with st.expander(
            "🧮 Evaluation Rubric — criteria used by AI-assisted grading",
            expanded=not rubric_items,
        ):
            st.caption(
                "Define marking criteria once per assignment. **Objective** items are "
                "graded locally by exact/normalized/numeric matching (free, deterministic). "
                "**Descriptive** and **Coding** items are evaluated by Gemini as "
                "suggestions only — a teacher always makes the final decision. "
                "Code is never executed."
            )
            rubric_rows = []
            for c in rubric_items:
                exp = c.get("expected") if isinstance(c.get("expected"), dict) else {}
                rubric_rows.append({
                    "criterion": c["criterion"],
                    "kind": c["kind"],
                    "max_marks": c["max_marks"],
                    "accepted_answers": "\n".join(exp.get("accepted", [])) if exp else "",
                    "match_mode": exp.get("match", "normalized") if exp else "",
                    "tolerance": exp.get("tolerance", 0) if exp else 0,
                })
            if not rubric_rows:
                rubric_rows = [{
                    "criterion": "", "kind": "descriptive", "max_marks": 10,
                    "accepted_answers": "", "match_mode": "", "tolerance": 0,
                }]
            rubric_df = pd.DataFrame(rubric_rows)
            edited_df = st.data_editor(
                rubric_df,
                num_rows="dynamic",
                key=f"rubric_ed_{chosen_assign_id}",
                use_container_width=True,
                column_config={
                    "criterion": st.column_config.TextColumn("Criterion", required=True),
                    "kind": st.column_config.SelectboxColumn(
                        "Kind", options=["objective", "descriptive", "coding"], required=True
                    ),
                    "max_marks": st.column_config.NumberColumn("Max marks", min_value=1, max_value=100, required=True),
                    "accepted_answers": st.column_config.TextColumn(
                        "Accepted answers (objective only, one per line)"
                    ),
                    "match_mode": st.column_config.SelectboxColumn(
                        "Match mode (objective)", options=["", "exact", "normalized", "numeric"]
                    ),
                    "tolerance": st.column_config.NumberColumn("Tolerance (numeric)", min_value=0.0),
                },
            )
            if st.button("💾 Save rubric", key=f"rubric_save_{chosen_assign_id}", type="primary"):
                built = []
                for _, row in edited_df.iterrows():
                    name = str(row.get("criterion") or "").strip()
                    if not name:
                        continue
                    kind = str(row.get("kind") or "descriptive")
                    marks = int(row.get("max_marks") or 0)
                    item = {"criterion": name, "kind": kind, "max_marks": marks}
                    if kind == "objective":
                        accepted = [
                            a.strip() for a in str(row.get("accepted_answers") or "").splitlines() if a.strip()
                        ]
                        match = str(row.get("match_mode") or "normalized") or "normalized"
                        item["expected"] = {
                            "accepted": accepted,
                            "match": match if match else "normalized",
                            "tolerance": float(row.get("tolerance") or 0),
                        }
                    built.append(item)
                try:
                    db.upsert_assignment_rubric(chosen_assign_id, teacher_id, built)
                    st.success("Rubric saved.")
                    st.rerun()
                except (ValueError, PermissionError, sqlite3.Error) as error:
                    st.error(str(error))

        # ---------- AI EVALUATIONS for this assignment ----------
        try:
            ai_evals = db.get_auto_evaluations_for_assignment(chosen_assign_id, teacher_id)
        except (PermissionError, sqlite3.Error) as error:
            st.error(str(error))
            ai_evals = []
        evals_by_sub = {}
        for e in ai_evals:
            evals_by_sub.setdefault(e["submission_id"], e)

        try:
            subs = get_assignment_submissions(chosen_assign_id, teacher_id)
        except (PermissionError, sqlite3.Error) as error:
            st.error(str(error))
            subs = []

        if not subs:
            st.info("No student submissions received for this assignment yet.")
        else:
            for sub in subs:
                status_color = "#059669" if sub["status"] == "Graded" else "#d97706"
                st.markdown(f"""
                <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 18px; margin-bottom: 16px; box-shadow: 0 2px 6px rgba(0,0,0,0.03);">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
                        <div>
                            <span style="font-size: 1.1rem; font-weight: 800; color: #0f172a;">{html.escape(str(sub.get('student_avatar', '🎓')))} {html.escape(sub['student_name'])}</span>
                            <span style="color: #64748b; font-size: 0.82rem; margin-left: 8px;">({html.escape(sub['student_email'])})</span>
                        </div>
                        <span style="background: #f8fafc; border: 1px solid #e2e8f0; color: {status_color}; padding: 3px 12px; border-radius: 12px; font-weight: 700; font-size: 0.82rem;">
                            Status: {sub['status']} • Score: {sub['score_xp']} XP
                        </span>
                    </div>
                </div>
                """, unsafe_allow_html=True)

                st.markdown("**Student Submission Code / Output:**")
                st.code(sub["submission_text"], language="python")

                # Grading Form
                with st.form(f"grade_form_{sub['id']}"):
                    g_col1, g_col2 = st.columns([1, 3])
                    with g_col1:
                        assignment_max_xp = next(
                            item["max_xp"] for item in assignments
                            if item["id"] == chosen_assign_id
                        )
                        score_input = st.number_input(
                            "Award XP Points",
                            min_value=0,
                            max_value=assignment_max_xp,
                            value=min(int(sub["score_xp"] or assignment_max_xp), assignment_max_xp),
                            step=1,
                            key=f"score_{sub['id']}",
                        )
                    with g_col2:
                        feedback_input = st.text_input("Instructor Written Feedback", value=sub.get("teacher_feedback", ""), placeholder="e.g. Excellent solution, clean vectorization!", key=f"fb_{sub['id']}")

                    grade_btn = st.form_submit_button("✅ Save Grade & Credit XP to Student", use_container_width=True, type="primary")
                    if grade_btn:
                        try:
                            grade_student_submission(
                                sub["id"], teacher_id, int(score_input), feedback_input
                            )
                        except (ValueError, PermissionError, sqlite3.Error) as error:
                            st.error(str(error))
                        else:
                            st.success(f"Graded submission for {sub['student_name']}.")
                            st.rerun()

                # ---------- AI ASSISTED EVALUATION ----------
                ev = evals_by_sub.get(sub["id"])
                if ev and ev["status"] == "pending" and ev["is_stale"]:
                    st.warning(
                        "⚠️ A pending AI evaluation exists but its inputs changed "
                        "(submission, rubric or assignment spec). It is stale — "
                        "regenerate before reviewing."
                    )
                    if st.button("🔄 Regenerate AI evaluation", key=f"aieval_regen_{sub['id']}"):
                        try:
                            rubric_now = db.get_assignment_rubric(chosen_assign_id, teacher_id)
                            ctx = db.get_assignment_eval_context(chosen_assign_id, teacher_id)
                            payload, model, gen_err = assignment_eval.generate_rubric_evaluation(
                                ctx, rubric_now, sub["submission_text"]
                            )
                            if gen_err:
                                st.error(f"Generation failed: {gen_err}")
                            else:
                                db.create_auto_evaluation(
                                    teacher_id, sub["id"], "rubric_ai",
                                    payload["suggested_marks"], ctx["max_marks"],
                                    payload["confidence"], payload["reasoning"],
                                    payload["breakdown"], model or "gemini",
                                )
                                st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as error:
                            st.error(str(error))
                elif ev and ev["status"] == "pending":
                    conf_color = {"high": "#059669", "medium": "#d97706", "low": "#dc2626"}.get(ev["confidence"], "#64748b")
                    st.markdown(f"""
                    <div style="background:#f8fafc;border:1px solid #e2e8f0;border-left:4px solid #7c3aed;border-radius:10px;padding:12px 16px;margin:8px 0;">
                        <b style="color:#0f172a;">🤖 AI Suggested Evaluation</b>
                        <span style="color:{conf_color};font-weight:700;font-size:0.8rem;margin-left:8px;">confidence: {ev['confidence'] or 'n/a'}</span>
                        <p style="color:#475569;font-size:0.85rem;margin:6px 0 0 0;">{html.escape(ev['reasoning'] or '')}</p>
                    </div>
                    """, unsafe_allow_html=True)
                    if ev.get("breakdown"):
                        st.dataframe([{
                            "Criterion": b.get("criterion"),
                            "Kind": b.get("kind"),
                            "Marks": b.get("marks"),
                            "Of": b.get("max_marks"),
                            "Note": (b.get("explanation") or b.get("detail") or "")[:160],
                        } for b in ev["breakdown"]], use_container_width=True, hide_index=True)
                    st.caption(
                        f"Suggested marks: {ev['suggested_marks']} / {ev['max_marks']} "
                        "(suggestion only — you decide the final XP and feedback). "
                        "Code is never executed; this is static AI analysis."
                    )
                    prop_xp = None
                    if ev["suggested_marks"] is not None and ev["max_marks"]:
                        prop_xp = round(ev["suggested_marks"] / ev["max_marks"] * assignment_max_xp)
                    with st.form(f"aieval_approve_{ev['id']}"):
                        ax1, ax2 = st.columns([1, 3])
                        with ax1:
                            approve_xp = st.number_input(
                                "Award XP",
                                min_value=0, max_value=assignment_max_xp,
                                value=min(int(prop_xp if prop_xp is not None else sub["score_xp"] or assignment_max_xp), assignment_max_xp),
                                step=1, key=f"aiev_xp_{ev['id']}",
                            )
                        with ax2:
                            approve_fb = st.text_area(
                                "Feedback to student",
                                value=(ev["reasoning"] or "")[:500],
                                height=80, key=f"aiev_fb_{ev['id']}",
                            )
                        b1, b2 = st.columns(2)
                        with b1:
                            ok_btn = st.form_submit_button("✅ Approve & Apply Grade", type="primary", use_container_width=True)
                        with b2:
                            rej_btn = st.form_submit_button("✖ Reject suggestion", use_container_width=True)
                        if ok_btn:
                            try:
                                db.approve_auto_evaluation(ev["id"], teacher_id, int(approve_xp), approve_fb)
                                st.success("AI evaluation approved and grade applied.")
                                st.rerun()
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                        if rej_btn:
                            try:
                                db.reject_auto_evaluation(ev["id"], teacher_id)
                                st.info("AI suggestion rejected; no grade was changed.")
                                st.rerun()
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                else:
                    if st.button("✨ Generate AI evaluation", key=f"aieval_{sub['id']}"):
                        try:
                            rubric_now = db.get_assignment_rubric(chosen_assign_id, teacher_id)
                            if not rubric_now:
                                st.warning("Define an evaluation rubric above first.")
                            else:
                                ctx = db.get_assignment_eval_context(chosen_assign_id, teacher_id)
                                with st.spinner("Evaluating with AI..."):
                                    payload, model, gen_err = assignment_eval.generate_rubric_evaluation(
                                        ctx, rubric_now, sub["submission_text"]
                                    )
                                if gen_err:
                                    st.error(f"AI evaluation failed: {gen_err}")
                                else:
                                    db.create_auto_evaluation(
                                        teacher_id, sub["id"], "rubric_ai",
                                        payload["suggested_marks"], ctx["max_marks"],
                                        payload["confidence"], payload["reasoning"],
                                        payload["breakdown"], model or "gemini",
                                    )
                                    st.success("AI evaluation generated — review it below.")
                                    st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as error:
                            st.error(str(error))

        # Assignment reach: every student enrolled in the course, with submission status
        try:
            roster_rows = get_assignment_roster(chosen_assign_id, teacher_id)
        except (PermissionError, sqlite3.Error) as error:
            roster_rows = []
            st.error(str(error))
        if roster_rows:
            submitted_count = sum(1 for r in roster_rows if r["status"] != "Pending Submission")
            st.markdown(
                f"<h5 style='color: #0f172a; font-weight: 700; margin-top: 24px;'>"
                f"Assignment Reach — {submitted_count}/{len(roster_rows)} students submitted</h5>",
                unsafe_allow_html=True,
            )
            st.markdown(
                "<p style='color: #64748b; font-size: 0.9rem;'>Every student enrolled in this "
                "course sees the assignment. Pending students have not submitted yet.</p>",
                unsafe_allow_html=True,
            )
            for r in roster_rows:
                r_status = r["status"]
                r_color = "#059669" if r_status == "Graded" else ("#4f46e5" if r_status == "Submitted" else "#d97706")
                r_detail = ""
                if r_status != "Pending Submission":
                    r_detail = f" • Submitted {str(r['submitted_at'])[:16]}"
                    if r["graded_at"]:
                        r_detail += f" • Graded {str(r['graded_at'])[:16]}"
                st.markdown(
                    f"""
                    <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 10px 16px; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center;">
                        <span style="font-weight: 600; color: #0f172a;">{html.escape(str(r.get('student_avatar') or '🎓'))} {html.escape(r['student_name'])}</span>
                        <span style="color: {r_color}; font-weight: 700; font-size: 0.85rem;">{html.escape(r_status)}{html.escape(r_detail)}</span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

# -------------------------------------------------------------
# TAB: AUTHORIZED COURSE PROGRESS
# -------------------------------------------------------------
with tab_progress:
    st.markdown("### Learner progress in your managed courses")
    if not courses:
        st.info("Create and publish a course to view enrolled student progress.")
    else:
        progress_courses = {
            item["id"]: item["title"]
            for item in courses
            if item["course_type"] != "legacy"
        }
        if not progress_courses:
            st.info("No managed courses are available for progress reports.")
        else:
            progress_course_id = st.selectbox(
                "Course",
                list(progress_courses),
                format_func=lambda value: progress_courses[value],
                key="progress_course_id",
            )
            try:
                progress_rows = db.get_teacher_course_progress(
                    teacher_id, progress_course_id
                )
            except (PermissionError, sqlite3.Error) as error:
                st.error(str(error))
                progress_rows = []
            if progress_rows:
                st.dataframe([{
                    "Student": row["student_name"],
                    "Progress": f"{row['progress_pct']}%",
                    "Topics completed": f"{row['completed_topics']}/{row['total_topics']}",
                    "Topic quiz average": f"{row['average_quiz_pct']}%",
                    "Last active": row["last_accessed"] or "—",
                } for row in progress_rows], use_container_width=True)
                try:
                    quiz_attempt_rows = db.get_topic_quiz_attempts_for_teacher(
                        teacher_id, progress_course_id
                    )
                except (PermissionError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    if quiz_attempt_rows:
                        st.markdown("#### Topic quiz attempts")
                        st.dataframe([{
                            "Student": row["student_name"],
                            "Quiz": row["quiz_title"],
                            "Score": f"{row['score']}/{row['total_marks']}",
                            "Percentage": f"{fmt_marks(row['percentage'])}%",
                            "Passed": row["passed"],
                            "Attempted": row["attempted_at"],
                        } for row in quiz_attempt_rows], use_container_width=True)
            else:
                st.info("No students are enrolled in this course yet.")


# -------------------------------------------------------------
# TAB: COURSE-SCOPED LEADERBOARD
# -------------------------------------------------------------
with tab_leaderboard:
    st.markdown("### Learner performance in your courses")
    st.caption("Rankings use only progress and topic quiz attempts from courses you manage.")
    if not leaderboard:
        st.info("No students are enrolled in your managed courses yet.")
    else:
        st.dataframe([{
            "Rank": item["rank"],
            "Student": item["name"],
            "Course progress": f"{item['course_progress_pct']}%",
            "Topic quiz average": f"{item['quiz_average_pct']}%",
        } for item in leaderboard], use_container_width=True)


# -------------------------------------------------------------
# TAB: AI TOOLS — QUESTION PAPER STUDIO + TEACHER ASSISTANT
# -------------------------------------------------------------
from utils import question_paper_gen  # noqa: E402

with tab_ai_tools:
    st.markdown("### AI Question Paper Studio")
    st.caption(
        "Generate draft question papers with Gemini, review and edit every "
        "question, then explicitly approve before students can see them. "
        "Papers are stored separately from quizzes and diagnostic assessments."
    )

    papers = db.get_question_papers(teacher_id)

    # --- Generate a new draft ---
    with st.expander("✨ Generate a new question paper", expanded=not papers):
        if not courses:
            st.info("Create or be assigned a course before generating papers.")
        else:
            qp_course_options = {c["title"]: c["id"] for c in courses}
            gen_course_title = st.selectbox(
                "Course", list(qp_course_options.keys()), key="qp_course"
            )
            gen_course_id = qp_course_options[gen_course_title]
            topic_label = st.text_input(
                "Topic / chapter label",
                placeholder="e.g. Control Flow, Transformers, Normalization",
                key="qp_topic",
            )
            st.markdown('<div id="teacher-qp-form-marker"></div>', unsafe_allow_html=True)
            col_d1, col_d2, col_d3 = st.columns(3)
            with col_d1:
                difficulty = st.selectbox("Difficulty", list(question_paper_gen.DIFFICULTIES), key="qp_diff")
            with col_d2:
                qtypes = st.multiselect(
                    "Question types",
                    ["mcq", "short", "long"],
                    default=["mcq", "short"],
                    format_func=lambda t: question_paper_gen.QTYPE_LABELS[t],
                    key="qp_types",
                )
            with col_d3:
                qcount = st.number_input("Questions", 1, 50, 10, key="qp_count")
            total_marks = st.number_input("Total marks (0 = auto)", 0, 500, 0, key="qp_marks")

            if st.button("Generate draft paper", type="primary", key="qp_generate"):
                if not topic_label.strip():
                    st.error("Enter a topic label.")
                elif not qtypes:
                    st.error("Select at least one question type.")
                else:
                    with st.spinner("Generating questions with Gemini..."):
                        questions, gen_error = question_paper_gen.generate_paper_questions(
                            course_title=gen_course_title,
                            topic_label=topic_label.strip(),
                            difficulty=difficulty,
                            qtypes=qtypes,
                            count=int(qcount),
                            total_marks=int(total_marks),
                        )
                    if gen_error:
                        st.error(f"Generation failed ({gen_error}). You can still author questions manually below.")
                    else:
                        try:
                            paper_id = db.create_question_paper(
                                teacher_id=teacher_id,
                                course_id=gen_course_id,
                                topic_label=topic_label.strip(),
                                difficulty=difficulty,
                                questions=questions,
                            )
                        except (ValueError, sqlite3.Error, PermissionError) as err:
                            st.error(f"Could not save the paper: {err}")
                        else:
                            st.success(f"Draft paper #{paper_id} created with {len(questions)} questions. Review it below before approving.")
                            st.rerun()

    st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)

    # --- Existing papers ---
    if not papers:
        st.info("No question papers yet. Generate a draft above.")
    else:
        st.markdown("<b style='color:#0f172a;'>Your question papers</b>", unsafe_allow_html=True)
        for paper in papers:
            status_badge = (
                "<span style='background:#dcfce7;color:#166534;padding:2px 10px;"
                "border-radius:12px;font-size:0.75rem;font-weight:700;'>APPROVED</span>"
                if paper["status"] == "approved" else
                "<span style='background:#fef3c7;color:#92400e;padding:2px 10px;"
                "border-radius:12px;font-size:0.75rem;font-weight:700;'>DRAFT</span>"
            )
            with st.expander(
                f"#{paper['id']} — {paper['course_title']} • {paper['topic_label']} "
                f"({paper['difficulty']}, {paper['total_marks']} marks, "
                f"{paper['question_count']} questions) {status_badge}",
                expanded=False,
            ):
                try:
                    qs = db.get_paper_questions(paper["id"], teacher_id)
                except (PermissionError, sqlite3.Error) as err:
                    st.error(str(err))
                    continue

                for idx, q in enumerate(qs, 1):
                    st.markdown(f"**Q{idx}.** [{q['qtype'].upper()} — {q['marks']}m] {html.escape(q['prompt'])}")
                    if q.get("options"):
                        st.caption("Options: " + " | ".join(html.escape(str(o)) for o in q["options"]))
                    if q.get("answer_key"):
                        st.caption(f"Answer key: {html.escape(str(q['answer_key']))}")
                    if q.get("model_answer"):
                        st.caption(f"Model answer: {html.escape(str(q['model_answer']))}")
                    c1, c2 = st.columns([3, 1])
                    with c2:
                        if st.button("Delete", key=f"qp_del_{q['id']}"):
                            try:
                                db.delete_paper_question(q["id"], teacher_id)
                                st.rerun()
                            except (PermissionError, sqlite3.Error) as err:
                                st.error(str(err))
                    with st.expander(f"Edit Q{idx}", expanded=False):
                        eq_prompt = st.text_area(
                            "Question text", value=q["prompt"], key=f"eq_p_{q['id']}"
                        )
                        eq_marks = st.number_input(
                            "Marks", 1, 50, int(q["marks"]), key=f"eq_m_{q['id']}"
                        )
                        eq_fields = {"prompt": eq_prompt, "marks": int(eq_marks)}
                        if q["qtype"] == "mcq":
                            eq_opts_text = st.text_area(
                                "Options (one per line)",
                                value="\n".join(q.get("options") or []),
                                key=f"eq_o_{q['id']}",
                            )
                            eq_fields["options"] = [
                                o.strip() for o in eq_opts_text.splitlines() if o.strip()
                            ]
                            eq_fields["answer_key"] = st.text_input(
                                "Correct option (A-D)", value=q.get("answer_key") or "",
                                key=f"eq_k_{q['id']}",
                            )
                        else:
                            eq_fields["model_answer"] = st.text_area(
                                "Model answer", value=q.get("model_answer") or "",
                                key=f"eq_a_{q['id']}",
                            )
                        if st.button("Save changes", key=f"eq_save_{q['id']}"):
                            try:
                                db.update_paper_question(q["id"], teacher_id, **eq_fields)
                                st.success("Question updated.")
                                st.rerun()
                            except (ValueError, PermissionError, sqlite3.Error) as err:
                                st.error(str(err))
                    st.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)

                # Manual question add
                with st.expander("Add a manual question", expanded=False):
                    mq_type = st.selectbox("Type", ["mcq", "short", "long"], key=f"mq_type_{paper['id']}")
                    mq_prompt = st.text_area("Question", key=f"mq_prompt_{paper['id']}")
                    mq_marks = st.number_input("Marks", 1, 50, 1, key=f"mq_marks_{paper['id']}")
                    mq_opts = mq_key = mq_model = None
                    if mq_type == "mcq":
                        mq_opts_text = st.text_area("Options (one per line)", key=f"mq_opts_{paper['id']}")
                        mq_opts = [o.strip() for o in mq_opts_text.splitlines() if o.strip()]
                        mq_key = st.text_input("Correct option (A/B/C/D or text)", key=f"mq_key_{paper['id']}")
                    else:
                        mq_model = st.text_area("Model answer", key=f"mq_model_{paper['id']}")
                    if st.button("Add question", key=f"mq_add_{paper['id']}"):
                        try:
                            db.add_paper_question(paper["id"], teacher_id, {
                                "qtype": mq_type, "prompt": mq_prompt,
                                "options": mq_opts, "answer_key": mq_key,
                                "model_answer": mq_model, "marks": int(mq_marks),
                            })
                            st.success("Question added.")
                            st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as err:
                            st.error(str(err))

                # Status control — approval is explicit and reversible to draft
                sc1, sc2 = st.columns(2)
                with sc1:
                    if paper["status"] == "draft":
                        if st.button("✅ Approve for students", type="primary", key=f"qp_approve_{paper['id']}"):
                            try:
                                db.set_paper_status(paper["id"], teacher_id, "approved")
                                st.success("Paper approved — enrolled students can now view it.")
                                st.rerun()
                            except (PermissionError, sqlite3.Error) as err:
                                st.error(str(err))
                    else:
                        if st.button("↩️ Revert to draft", key=f"qp_revert_{paper['id']}"):
                            try:
                                db.set_paper_status(paper["id"], teacher_id, "draft")
                                st.rerun()
                            except (PermissionError, sqlite3.Error) as err:
                                st.error(str(err))
                with sc2:
                    st.caption(
                        "Approved papers are visible to enrolled students only. "
                        "They never affect quizzes or diagnostic scores."
                    )

    # --- Question Paper Submissions (manual evaluation) ---
    st.markdown("<hr style='margin: 24px 0; border: none; border-top: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
    st.markdown("### 📝 Question Paper Submissions")
    st.caption(
        "Student answers to approved practice papers in your managed courses. "
        "Marks and feedback stay hidden from students until you publish the evaluation."
    )

    try:
        paper_subs = db.get_teacher_paper_submissions(teacher_id)
    except sqlite3.Error as err:
        st.error(f"Could not load paper submissions: {err}")
        paper_subs = []

    if not paper_subs:
        st.info("No question paper submissions yet.")
    else:
        pending_count = sum(1 for s in paper_subs if s["status"] == "submitted")
        st.caption(f"{pending_count} awaiting evaluation • {len(paper_subs) - pending_count} checked")
        for sub in paper_subs:
            status_label = "✅ CHECKED" if sub["status"] == "checked" else "🕓 SUBMITTED"
            with st.expander(
                f"{sub['student_avatar']} {sub['student_name']} — {sub['topic_label']} "
                f"({sub['course_title']}) [{status_label}]",
                expanded=sub["submission_id"] == tn_jump_paper_sub_id,
            ):
                try:
                    detail = db.get_paper_submission_detail(sub["submission_id"], teacher_id)
                except (PermissionError, sqlite3.Error) as err:
                    st.error(str(err))
                    continue

                if detail["status"] == "checked":
                    st.markdown(
                        f"**Published result:** {fmt_marks(detail['total_awarded'])}/"
                        f"{fmt_marks(detail['total_max'])} marks"
                        + (f" — {detail['feedback']}" if detail.get("feedback") else "")
                    )
                    for i, q in enumerate(detail["questions"], 1):
                        st.markdown(
                            f"**Q{i}.** [{q['qtype'].upper()} — {q['marks']}m] "
                            f"{html.escape(q['prompt'])}"
                        )
                        st.caption(f"Student answer: {html.escape(str(q['student_answer'] or '(blank)')[:300])}")
                        st.caption(
                            f"Awarded: {fmt_marks(q['awarded_marks'])}/{fmt_marks(q['marks'])}m"
                            + (f" • Note: {html.escape(str(q['teacher_note']))}" if q.get("teacher_note") else "")
                        )
                    continue

                st.caption(f"Submitted: {str(detail['submitted_at'])[:16]}")
                with st.form(f"ppe_{sub['submission_id']}"):
                    marks_inputs = {}
                    notes_inputs = {}
                    for i, q in enumerate(detail["questions"], 1):
                        st.markdown(
                            f"**Q{i}.** [{q['qtype'].upper()} — {q['marks']}m] "
                            f"{html.escape(q['prompt'])}"
                        )
                        if q["qtype"] == "mcq" and q.get("options"):
                            st.caption("Options: " + " | ".join(str(o) for o in q["options"]))
                        if q.get("answer_key"):
                            st.caption(f"Answer key: {html.escape(str(q['answer_key']))}")
                        if q.get("model_answer"):
                            st.caption(f"Model answer: {html.escape(str(q['model_answer'])[:300])}")
                        st.caption(f"Student answer: {html.escape(str(q['student_answer'] or '(blank)')[:300])}")
                        c_m, c_n = st.columns([1, 3])
                        with c_m:
                            marks_inputs[q["id"]] = st.number_input(
                                "Marks", 0.0, float(q["marks"]), 0.0, 0.5,
                                key=f"psm_{sub['submission_id']}_{q['id']}",
                            )
                        with c_n:
                            notes_inputs[q["id"]] = st.text_input(
                                "Note (optional)", key=f"psn_{sub['submission_id']}_{q['id']}",
                            )
                        st.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)
                    p_feedback = st.text_area(
                        "Overall feedback", key=f"psf_{sub['submission_id']}", height=70,
                    )
                    if st.form_submit_button("✅ Publish evaluation", type="primary"):
                        try:
                            db.evaluate_paper_submission(
                                submission_id=sub["submission_id"],
                                teacher_id=teacher_id,
                                marks_map=marks_inputs,
                                feedback=p_feedback,
                                notes_map=notes_inputs,
                            )
                            st.success("Evaluation published — the student can now see marks and feedback.")
                            st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as err:
                            st.error(str(err))

    st.markdown("<hr style='margin: 24px 0; border: none; border-top: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
    st.markdown("### 🤖 AI Teacher Assistant")
    st.caption(
        "Insights computed from verified records of your managed courses only. "
        "Students without enrollment data are not listed."
    )

    assistant = None
    try:
        with st.spinner("Analyzing verified class data..."):
            assistant = db.get_teacher_assistant_summary(teacher_id)
    except Exception:
        st.error(
            "The AI Teacher Assistant could not load class insights right "
            "now. Please try again later."
        )
    if assistant is not None and assistant["insufficient_data"]:
        if assistant["insufficient_reason"]:
            st.info(assistant["insufficient_reason"])
    elif assistant is not None:
        ac1, ac2, ac3, ac4 = st.columns(4)
        with ac1:
            st.metric("Managed courses", len(assistant["courses"]))
        with ac2:
            st.metric("Students needing attention", len(assistant["struggling_students"]))
        with ac3:
            st.metric("Pending evaluations", assistant["pending_evaluations"])
        with ac4:
            quiz_attempts = sum(c["quiz_attempts"] for c in assistant.get("course_quizzes", []))
            st.metric("Course quiz attempts", quiz_attempts)

        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
        st.markdown("<b style='color:#0f172a;'>Course overview (verified data)</b>", unsafe_allow_html=True)
        st.dataframe([{
            "Course": c["title"], "Type": c["type"], "Category": c["category"] or "—",
            "Enrolled": c["enrolled"], "Avg Progress": f"{c['avg_progress_pct']}%",
            "Completed": c["completed"],
        } for c in assistant["courses"]], use_container_width=True, hide_index=True)

        course_quizzes = assistant.get("course_quizzes", [])
        if any(c["quiz_attempts"] for c in course_quizzes):
            st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
            st.markdown("<b style='color:#0f172a;'>Course-wise Quiz Performance</b>", unsafe_allow_html=True)
            st.caption(
                "From topic quizzes embedded in your courses — each attempt is "
                "linked to a specific course."
            )
            st.dataframe([{
                "Course": c["title"],
                "Quiz attempts": c["quiz_attempts"],
                "Students tested": c["students_tested"],
                "Avg score": f"{c['avg_pct']}%" if c["avg_pct"] is not None else "No Data Available",
                "Pass rate": f"{c['pass_rate']}%" if c["pass_rate"] is not None else "No Data Available",
            } for c in course_quizzes if c["quiz_attempts"]],
                use_container_width=True, hide_index=True)
            weak_rows = [
                {"Course": c["title"], "Topic": w["topic"],
                 "Attempts": w["attempts"], "Avg score": f"{w['avg_pct']}%",
                 "Fails": w["fails"], "Pass mark": f"{w['passing_pct']}%"}
                for c in course_quizzes for w in c["weak_topics"]
            ]
            if weak_rows:
                st.markdown("<b style='color:#0f172a;'>Difficult course topics (verified)</b>", unsafe_allow_html=True)
                st.dataframe(weak_rows, use_container_width=True, hide_index=True)
                st.markdown("<b style='color:#0f172a;'>Suggested practice</b>", unsafe_allow_html=True)
                for c in course_quizzes:
                    for w in c["weak_topics"][:3]:
                        st.markdown(
                            f"- Assign additional practice on **{html.escape(w['topic'])}** "
                            f"in {html.escape(c['title'])} "
                            f"(avg {w['avg_pct']}% vs pass mark {w['passing_pct']}%)."
                        )
        else:
            st.caption(
                "No topic quiz attempts recorded yet in your courses. "
                "Course-wise quiz performance will appear here once students "
                "attempt embedded topic quizzes."
            )

        if assistant["struggling_students"]:
            st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
            st.markdown("<b style='color:#0f172a;'>Students who may need attention</b>", unsafe_allow_html=True)
            for s in assistant["struggling_students"]:
                diag_line = (
                    f"Platform diagnostic avg: {s['diagnostic_avg']}% (unscoped)<br/>"
                    if s.get("diagnostic_avg") is not None else ""
                )
                st.markdown(f"""
                <div class="learnai-card" style="border-left: 4px solid #d97706;">
                    <b style="color:#0f172a;">{s['avatar']} {html.escape(s['name'])}</b>
                    <span style="color:#64748b; font-size:0.82rem;"> • {html.escape(', '.join(s['courses']))}</span>
                    <p style="color:#475569; font-size:0.85rem; margin:4px 0 0 0;">
                        Progress: {s['avg_progress_pct']}% • Course quiz avg: {s['quiz_avg'] if s['quiz_avg'] is not None else 'No Data Available'}% • Submissions: {s['total_submissions']} ({s['pending']} pending)<br/>
                        {diag_line}
                        <b>Why flagged:</b> {'; '.join(s['attention_reasons'])}
                    </p>
                </div>
                """, unsafe_allow_html=True)
        else:
            st.success("No student currently meets the attention criteria.")

        platform_diag = assistant.get("platform_diagnostics", {})
        if platform_diag.get("tracks") or assistant["difficult_topics"]:
            st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
            st.markdown("<b style='color:#0f172a;'>Platform-wide Diagnostic Performance</b>", unsafe_allow_html=True)
            st.caption(
                "From the Diagnostic Assessment Arena. These results are "
                "platform-wide and are NOT linked to any specific course — "
                "they are shown separately from course-wise data."
            )
            if platform_diag.get("tracks"):
                st.dataframe([{
                    "Track": t["track"], "Attempts": t["attempts"],
                    "Avg score": f"{t['avg_pct']}%",
                } for t in platform_diag["tracks"]],
                    use_container_width=True, hide_index=True)
            if assistant["difficult_topics"]:
                st.markdown("<b style='color:#0f172a;'>Frequently missed diagnostic areas (unscoped)</b>", unsafe_allow_html=True)
                st.dataframe([{
                    "Area": t["area"], "Mentions": t["mentions"],
                    "Scope": t.get("scope", "platform"),
                } for t in assistant["difficult_topics"]], use_container_width=True, hide_index=True)

        if st.button("✨ Generate AI class summary", key="ta_gemini"):
            import json as _json
            facts = {
                "courses": [{"title": c["title"], "enrolled": c["enrolled"],
                             "avg_progress": c["avg_progress_pct"]} for c in assistant["courses"]],
                "students_needing_attention": len(assistant["struggling_students"]),
                "attention_reasons": sorted({
                    reason
                    for s in assistant["struggling_students"]
                    for reason in s["attention_reasons"]
                }),
                "difficult_areas": [t["area"] for t in assistant["difficult_topics"][:10]],
                "course_quiz_performance": [
                    {"course": c["title"], "attempts": c["quiz_attempts"],
                     "avg_pct": c["avg_pct"]}
                    for c in assistant.get("course_quizzes", [])
                ],
                "weak_course_topics": [
                    {"course": c["title"], "topic": w["topic"],
                     "avg_pct": w["avg_pct"]}
                    for c in assistant.get("course_quizzes", [])
                    for w in c["weak_topics"][:3]
                ],
                "pending_evaluations": assistant["pending_evaluations"],
            }
            from utils.ai_provider import call_gemini
            from utils.config import get_config_value
            api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
            if not api_key:
                st.info("Gemini API key is not configured; showing verified data only.")
            else:
                with st.spinner("Asking Gemini for a summary..."):
                    text, err = call_gemini(
                        api_key=api_key,
                        system_prompt=(
                            "You are LearnAI's teaching assistant. Summarize the "
                            "verified class data in 3-4 bullet points with concrete "
                            "suggestions. Never invent numbers or student details."
                        ),
                        contents=[{"role": "user", "parts": [{"text":
                            "Class data (JSON): " + _json.dumps(facts)}]}],
                    )
                if err or not text:
                    st.warning("Gemini summary unavailable; verified data above remains accurate.")
                else:
                    st.session_state["ta_gemini_summary"] = {"teacher_id": teacher_id, "text": text}
                    st.rerun()
        cached = st.session_state.get("ta_gemini_summary")
        if cached and cached.get("teacher_id") == teacher_id:
            st.markdown(f"""
            <div class="learnai-card" style="border-left: 4px solid #7c3aed;">
                <span class="badge badge-primary">Gemini Summary</span>
                <p style="color:#475569; font-size:0.9rem; margin:6px 0 0 0; white-space:pre-wrap;">{html.escape(cached['text'])}</p>
            </div>
            """, unsafe_allow_html=True)
