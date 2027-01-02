import streamlit as st
import importlib
from datetime import datetime
from html import escape as _html_escape
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.config import get_config_value
import database.data as db
from utils.session_roles import clear_other_role_sessions

# Dynamic reload fallback to ensure all functions are in memory
if not hasattr(db, "authenticate_parent"):
    importlib.reload(db)

authenticate_parent = getattr(db, "authenticate_parent", db.authenticate_parent)
register_parent = getattr(db, "register_parent", db.register_parent)
get_student_enrollments = db.get_student_enrollments
get_student_assessments = db.get_student_assessments
get_student_recommendations = db.get_student_recommendations
get_chat_history = db.get_chat_history
save_parent_note = db.save_parent_note
get_student_parent_notes = db.get_student_parent_notes
get_parent_notifications = db.get_parent_notifications
get_unread_parent_notification_count = db.get_unread_parent_notification_count
mark_parent_notification_read = db.mark_parent_notification_read
mark_all_parent_notifications_read = db.mark_all_parent_notifications_read

DEMO_PARENT_EMAIL = get_config_value("LEARNAI_DEMO_PARENT_EMAIL")
DEMO_PARENT_PASSWORD = get_config_value("LEARNAI_DEMO_PARENT_PASSWORD")

apply_custom_theme()
render_sidebar_header()

# Header Hero
st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <div style="display: flex; align-items: center; gap: 14px;">
        <span style="font-size: 38px;">👨‍👩‍👧</span>
        <div>
            <h2 style="margin: 0; color: #0f172a; font-weight: 800;">Parents & Guardians Portal</h2>
            <p style="color: #475569; font-size: 0.95rem; margin: 4px 0 0 0;">
                Secure guardian portal for tracking student learning velocity, assessment performance, and AI Tutor engagement.
            </p>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# -------------------------------------------------------------
# PARENT AUTHENTICATION GUARD
# -------------------------------------------------------------
# Guardian registration is authorized by the student signed in to this session.
if not st.session_state.get("parent_logged_in"):
    current_student = st.session_state.get("user") if st.session_state.get("logged_in") else None

    col_l1, col_l2, col_l3 = st.columns([1, 2.2, 1])
    with col_l2:
        st.markdown("""
        <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 16px; padding: 28px; box-shadow: 0 4px 14px rgba(0,0,0,0.04); margin: 20px 0;">
            <div style="text-align: center; margin-bottom: 20px;">
                <span style="font-size: 36px;">🔒</span>
                <h3 style="margin: 8px 0 4px 0; color: #0f172a; font-weight: 800;">Guardian Verification</h3>
                <p style="color: #64748b; font-size: 0.9rem; margin: 0;">
                    Please sign in to access your child's verified academic records.
                </p>
            </div>
        </div>
        """, unsafe_allow_html=True)

        tab_signin, tab_reg = st.tabs(["🔐 Guardian Sign In", "📝 Register New Guardian"])

        # -----------------------------
        # TAB 1: PARENT SIGN IN
        # -----------------------------
        with tab_signin:
            with st.form("parent_login_form"):
                login_id = st.text_input(
                    "Parent Email or Child's Email",
                    placeholder="e.g. parent@example.com or student@example.com",
                    help="Enter your parent email or your child's registered student email."
                )
                parent_pw = st.text_input("Password", type="password", placeholder="Enter your password")
                submitted = st.form_submit_button("Sign In to Guardian Portal", use_container_width=True, type="primary")

                if submitted:
                    if not login_id or not parent_pw:
                        st.error("Please provide both email and password.")
                    else:
                        parent_data, student_data = authenticate_parent(login_id, parent_pw)
                        if parent_data and student_data:
                            clear_other_role_sessions(st.session_state, "parent")
                            st.session_state["parent_logged_in"] = True
                            st.session_state["parent_user"] = parent_data
                            st.session_state["parent_student"] = student_data
                            from utils.session_token import issue_portal_token
                            st.session_state["auth_token"] = issue_portal_token(
                                "parent", pid=parent_data["id"],
                                sid=student_data["id"])
                            st.success(f"Welcome, {parent_data['parent_name']}! Loading {student_data['name']}'s records...")
                            st.rerun()
                        else:
                            st.error("Invalid credentials. Please verify your email and password.")

            # Fast 1-Click Demo Parent Account Login
            st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
            if st.button("⚡ Fast Sign In as Demo Parent Account", use_container_width=True, type="secondary"):
                if DEMO_PARENT_EMAIL and DEMO_PARENT_PASSWORD:
                    parent_data, student_data = authenticate_parent(DEMO_PARENT_EMAIL, DEMO_PARENT_PASSWORD)
                    if parent_data and student_data:
                        clear_other_role_sessions(st.session_state, "parent")
                        st.session_state["parent_logged_in"] = True
                        st.session_state["parent_user"] = parent_data
                        st.session_state["parent_student"] = student_data
                        from utils.session_token import issue_portal_token
                        st.session_state["auth_token"] = issue_portal_token(
                            "parent", pid=parent_data["id"],
                            sid=student_data["id"])
                        st.success("Signed in as the demo guardian!")
                        st.rerun()
                else:
                    st.info("Demo Parent Login is not configured.")

        # -----------------------------
        # TAB 2: REGISTER PARENT ACCOUNT
        # -----------------------------
        with tab_reg:
            if not current_student:
                st.info("The student must sign in before a guardian account can be linked.")
            else:
                st.caption(
                    f"This guardian account will be linked to the signed-in student "
                    f"({current_student.get('email', 'student account')})."
                )
                with st.form("parent_register_form"):
                    p_fullname = st.text_input("Parent / Guardian Full Name", placeholder="e.g. Mr. Rajesh Sharma")
                    p_reg_email = st.text_input("Your Parent Email", placeholder="e.g. parent@example.com")
                    p_reg_pw = st.text_input("Create Password", type="password", placeholder="Choose a secure password")
                    p_phone = st.text_input("Phone Number (Optional)", placeholder="e.g. +91 98765 43210")
                    reg_submitted = st.form_submit_button("Create Guardian Account & Link Child", use_container_width=True, type="primary")

                    if reg_submitted:
                        if not p_fullname or not p_reg_email or not p_reg_pw:
                            st.error("Please fill in all required fields.")
                        else:
                            success, msg, data = register_parent(
                                p_fullname,
                                p_reg_email,
                                p_reg_pw,
                                current_student.get("id"),
                                p_phone,
                            )
                            if success and data:
                                parent_data, student_data = data
                                clear_other_role_sessions(st.session_state, "parent")
                                st.session_state["parent_logged_in"] = True
                                st.session_state["parent_user"] = parent_data
                                st.session_state["parent_student"] = student_data
                                from utils.session_token import issue_portal_token
                                st.session_state["auth_token"] = issue_portal_token(
                                    "parent", pid=parent_data["id"],
                                    sid=student_data["id"])
                                st.success(msg)
                                st.rerun()
                            else:
                                st.error(msg)

    st.stop()


# -------------------------------------------------------------
# AUTHENTICATED GUARDIAN WORKSPACE
# -------------------------------------------------------------
parent_user = st.session_state.get("parent_user", {})
selected_student = st.session_state.get("parent_student", {})
parent_id = parent_user.get("id") if isinstance(parent_user, dict) else None
student_id = selected_student.get("id") if isinstance(selected_student, dict) else None
if (
    type(parent_id) is not int
    or type(student_id) is not int
    or parent_user.get("student_id") != student_id
    or not db.is_parent_authorized_for_student(parent_id, student_id)
):
    st.session_state["_auth_bridge_clear"] = True
    st.session_state["parent_logged_in"] = False
    st.session_state.pop("parent_user", None)
    st.session_state.pop("parent_student", None)
    st.session_state.pop("auth_token", None)
    st.error("Your guardian session is invalid or no longer linked. Please sign in again.")
    st.stop()

student_name = selected_student.get("name", "Student")
student_email = selected_student.get("email", "")


# Guardian Top Bar & Sign Out
st.markdown('<div id="topbar-marker"></div>', unsafe_allow_html=True)
col_top1, col_top2, col_top3 = st.columns([3, 0.6, 1])
with col_top1:
    st.markdown(f"""
    <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; padding: 10px 16px; margin: 10px 0 16px 0; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
        <div style="display: flex; align-items: center; gap: 10px;">
            <span style="font-size: 20px;">🛡️</span>
            <div>
                <span style="font-weight: 700; color: #0f172a; font-size: 0.92rem;">Guardian: {_html_escape(str(parent_user.get('parent_name', 'Guardian')))}</span>
                <span style="color: #64748b; font-size: 0.82rem; margin-left: 8px;">(Linked Child: <b style="color: #4f46e5;">{_html_escape(str(student_name))}</b> • {_html_escape(str(student_email))})</span>
            </div>
        </div>
        <span style="background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; padding: 2px 10px; border-radius: 12px; font-size: 0.75rem; font-weight: 700;">
            ● VERIFIED PARENT SESSION
        </span>
    </div>
    """, unsafe_allow_html=True)
with col_top2:
    unread_pn = get_unread_parent_notification_count(parent_id)
    bell_label = f"🔔 {unread_pn}" if unread_pn else "🔔"
    if st.button(bell_label, key="pn_bell", use_container_width=True,
                 help="Notifications"):
        st.session_state["pn_panel_open"] = not st.session_state.get(
            "pn_panel_open", False)
        st.rerun()
with col_top3:
    if st.button("🚪 Guardian Sign Out", use_container_width=True, type="secondary"):
        st.session_state["_auth_bridge_clear"] = True
        st.session_state["parent_logged_in"] = False
        st.session_state["parent_user"] = None
        st.session_state["parent_student"] = None
        st.session_state.pop("auth_token", None)
        st.rerun()

# -------------------------------------------------------------
# PARENT NOTIFICATION PANEL (native components)
# -------------------------------------------------------------
if st.session_state.get("pn_panel_open"):
    pn_items = get_parent_notifications(parent_id, limit=50)
    pn_left, pn_right = st.columns([5, 1])
    with pn_left:
        pn_badge = f" ` {unread_pn} new`" if unread_pn else ""
        st.markdown(f"🔔 **Notifications for {student_name}**{pn_badge}")
    with pn_right:
        if pn_items and unread_pn:
            if st.button("Mark all read", key="pn_mark_all",
                         type="secondary", use_container_width=True):
                mark_all_parent_notifications_read(parent_id)
                st.rerun()
    if not pn_items:
        st.markdown(
            "🔕 No notifications yet. Updates about your child's learning "
            "will appear here.")
    else:
        for n in pn_items:
            is_unread = not n["is_read"]
            with st.container(border=True):
                title_md = f"**{_html_escape(n['title'])}**"
                if is_unread:
                    title_md += "  ` NEW`"
                st.markdown(title_md)
                st.markdown(
                    f"<div style='font-size:0.85rem;color:#475569;line-height:1.45;'>{_html_escape(n['message'])}</div>",
                    unsafe_allow_html=True,
                )
                st.caption(str(n["created_at"])[:16].replace("T", " "))
                if is_unread:
                    p1, p2 = st.columns([3, 1])
                    with p1:
                        if st.button("Mark as read", key=f"pn_read_{n['id']}",
                                     use_container_width=True):
                            mark_parent_notification_read(n["id"], parent_id)
                            st.rerun()
                    with p2:
                        if st.button("✓", key=f"pn_check_{n['id']}",
                                     help="Mark as read",
                                     use_container_width=True):
                            mark_parent_notification_read(n["id"], parent_id)
                            st.rerun()
            st.markdown("<div style='height:6px;'></div>", unsafe_allow_html=True)

# Fetch detailed student records
enrollments = get_student_enrollments(student_id)
assessments = get_student_assessments(student_id)
recommendations = get_student_recommendations(student_id)
chat_history = get_chat_history(student_id, limit=20)
parent_notes = get_student_parent_notes(student_id)

# Metrics Calculation
enrolled_tracks = len(enrollments)
total_completed_lessons = sum(len(e["completed_modules"]) for e in enrollments)
avg_assessment_score = (
    round(sum(a["percentage"] for a in assessments) / len(assessments), 1)
    if assessments else 0
)

# Academic Health Index (0-100)
streak = selected_student.get("streak_days", 1)
xp = selected_student.get("xp_points", 0)
streak_factor = min(100, streak * 20)
course_factor = min(100, (total_completed_lessons / max(1, enrolled_tracks * 4)) * 100)
academic_health = round((avg_assessment_score * 0.4) + (course_factor * 0.3) + (streak_factor * 0.2) + min(10, (xp / 100) * 2), 1)
academic_health = min(99.0, max(20.0, academic_health))

health_badge_color = "#059669" if academic_health >= 75 else ("#d97706" if academic_health >= 50 else "#dc2626")
health_label = "Outstanding Velocity" if academic_health >= 85 else ("Steady Progress" if academic_health >= 70 else "Needs Reinforcement")

# Child Profile Banner
st.markdown(f"""
<div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 20px; margin: 10px 0 18px 0; box-shadow: 0 2px 8px rgba(0,0,0,0.03);">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px;">
        <div style="display: flex; align-items: center; gap: 14px;">
            <div style="font-size: 40px; background: #eef2ff; border-radius: 50%; width: 64px; height: 64px; display: flex; align-items: center; justify-content: center;">
                {_html_escape(str(selected_student.get('avatar', '🎓')))}
            </div>
            <div>
                <h3 style="margin: 0; color: #0f172a; font-weight: 800;">{_html_escape(str(student_name))}</h3>
                <div style="color: #64748b; font-size: 0.88rem; margin-top: 2px;">
                    Enrolled Goal: <b style="color: #4f46e5;">{_html_escape(str(selected_student.get('goal', 'Artificial Intelligence')))}</b>
                    • Skill Tier: <b style="color: #059669;">{_html_escape(str(selected_student.get('skill_level', 'Intermediate')))}</b>
                </div>
            </div>
        </div>
        <div style="display: flex; align-items: center; gap: 10px;">
            <div style="background: #f8fafc; border: 1px solid #e2e8f0; padding: 8px 16px; border-radius: 12px; text-align: center;">
                <div style="font-size: 1.15rem; font-weight: 800; color: {health_badge_color};">{academic_health} / 100</div>
                <div style="font-size: 0.72rem; color: #64748b; font-weight: 700; text-transform: uppercase;">Health Index ({health_label})</div>
            </div>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# 4 Key Overview Cards
kpi1, kpi2, kpi3, kpi4 = st.columns(4)
with kpi1:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #d97706;">🔥 {streak} Days</div>
        <div class="metric-label">Active Learning Streak</div>
    </div>
    """, unsafe_allow_html=True)

with kpi2:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #4f46e5;">{avg_assessment_score}%</div>
        <div class="metric-label">Quiz Mastery Average</div>
    </div>
    """, unsafe_allow_html=True)

with kpi3:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #059669;">{total_completed_lessons}</div>
        <div class="metric-label">Completed Lessons</div>
    </div>
    """, unsafe_allow_html=True)

with kpi4:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #7c3aed;">{xp} XP</div>
        <div class="metric-label">Platform Effort Points</div>
    </div>
    """, unsafe_allow_html=True)

st.markdown("<div style='height: 16px;'></div>", unsafe_allow_html=True)

# -------------------------------------------------------------
# 5 DETAILED TABS
# -------------------------------------------------------------
tab_progress, tab_quizzes, tab_tutor, tab_guidance, tab_notes = st.tabs([
    "📚 Curriculum Improvement",
    "🧠 Assessment History",
    "🤖 AI Tutor Doubts & Curiosity",
    "💡 Parent Advisory & Tips",
    "💌 Encouragement Notes"
])

# -------------------------------------------------------------
# TAB 1: CURRICULUM IMPROVEMENT
# -------------------------------------------------------------
with tab_progress:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Track-by-Track Completion Status</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Shows how far your child has progressed in each enrolled curriculum module.</p>", unsafe_allow_html=True)

    if not enrollments:
        st.info("The student has not enrolled in any tracks yet.")
    else:
        for course in enrollments:
            pct = course.get("progress_pct", 0)
            completed_count = len(course.get("completed_modules", []))
            total_count = len(course.get("modules", []))
            status_text = "Mastered" if pct >= 100 else ("In Active Progress" if pct > 0 else "Ready to Begin")
            status_color = "#059669" if pct >= 100 else ("#4f46e5" if pct > 0 else "#64748b")

            st.markdown(f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; margin-bottom: 12px; box-shadow: 0 1px 4px rgba(0,0,0,0.02);">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                    <div>
                        <span style="font-size: 1.1rem; margin-right: 6px;">{course.get('icon', '📚')}</span>
                        <b style="color: #0f172a; font-size: 1rem;">{course['title']}</b>
                        <span style="color: #64748b; font-size: 0.85rem; margin-left: 8px;">({course.get('level', 'Intermediate')} • {course.get('duration', '4 weeks')})</span>
                    </div>
                    <span style="color: {status_color}; font-size: 0.85rem; font-weight: 700; background: #f8fafc; padding: 3px 10px; border-radius: 8px; border: 1px solid #e2e8f0;">
                        {status_text} • {pct}%
                    </span>
                </div>
                <div style="display: flex; justify-content: space-between; font-size: 0.82rem; color: #64748b; margin-bottom: 4px;">
                    <span>Completed Modules: <b>{completed_count} of {total_count}</b></span>
                    <span>Last Accessed: {course.get('last_accessed', 'Recently')[:10]}</span>
                </div>
            </div>
            """, unsafe_allow_html=True)
            st.progress(pct / 100.0)

# -------------------------------------------------------------
# TAB 2: ASSESSMENT & QUIZ HISTORY
# -------------------------------------------------------------
with tab_quizzes:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Diagnostic Quiz Results & Improvement</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Diagnostic quizzes identify your child's natural strengths and highlight specific topics needing extra practice.</p>", unsafe_allow_html=True)

    if not assessments:
        st.info("No assessments have been taken yet.")
    else:
        for idx, test in enumerate(assessments):
            score_color = "#059669" if test["percentage"] >= 80 else ("#d97706" if test["percentage"] >= 60 else "#dc2626")
            level_label = f" · Level {test['level']}" if test.get("level") in (1, 2, 3, 4) else ""
            st.markdown(f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 18px; margin-bottom: 14px; box-shadow: 0 2px 6px rgba(0,0,0,0.02);">
                <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px;">
                    <div>
                        <span style="font-weight: 800; font-size: 1.05rem; color: #0f172a;">📝 {test['topic']}{level_label}</span>
                        <span style="color: #64748b; font-size: 0.82rem; margin-left: 8px;">Completed on {test.get('taken_at', '')[:10]}</span>
                    </div>
                    <div style="background: #f8fafc; border: 1px solid #e2e8f0; padding: 4px 12px; border-radius: 10px;">
                        <span style="font-weight: 800; font-size: 1.1rem; color: {score_color};">{test['percentage']}%</span>
                        <span style="color: #64748b; font-size: 0.85rem;"> ({test['score']}/{test['total']} correct)</span>
                    </div>
                </div>
                <div style="background: #f8fafc; border-left: 3px solid #4f46e5; border-radius: 4px; padding: 10px 14px; margin-top: 8px;">
                    <div style="font-size: 0.85rem; color: #475569; margin-bottom: 4px;">
                        <b style="color: #0f172a;">Identified Focus / Weak Areas:</b> {test.get('weak_areas', 'None detected')}
                    </div>
                    <div style="font-size: 0.85rem; color: #475569;">
                        <b style="color: #0f172a;">AI Pedagogical Feedback:</b> {test.get('feedback', 'Solid comprehension of concepts.')}
                    </div>
                </div>
            </div>
            """, unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB 3: AI TUTOR DOUBTS & INTELLECTUAL CURIOSITY
# -------------------------------------------------------------
with tab_tutor:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Intellectual Curiosity & AI Tutor Engagement</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>A breakdown of questions and concepts your child researched with their 24/7 AI tutor assistant.</p>", unsafe_allow_html=True)

    user_questions = [m for m in chat_history if m["role"] == "user"]

    if not user_questions:
        st.info("The student has not asked any questions to the AI Tutor yet.")
    else:
        st.markdown(f"<div style='font-size: 0.9rem; color: #4f46e5; font-weight: 700; margin-bottom: 12px;'>Recent Questions Asked by {_html_escape(str(student_name))} ({len(user_questions)} total):</div>", unsafe_allow_html=True)
        for q in user_questions[-6:]:
            st.markdown(f"""
            <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 16px; margin-bottom: 8px; display: flex; align-items: center; gap: 10px;">
                <span style="font-size: 20px;">💡</span>
                <span style="color: #0f172a; font-weight: 600; font-size: 0.92rem;">"{_html_escape(str(q['content']))}"</span>
            </div>
            """, unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB 4: ACTIONABLE GUIDANCE FOR PARENTS
# -------------------------------------------------------------
with tab_guidance:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>AI-Generated Home Support Guidance</h4>", unsafe_allow_html=True)
    st.markdown(f"<p style='color: #64748b; font-size: 0.9rem;'>Tailored recommendations to help you empower <b>{_html_escape(str(student_name))}</b> at home:</p>", unsafe_allow_html=True)

    recent_weak = "Machine Learning Model Selection and Overfitting"
    for a in assessments:
        if a.get("weak_areas") and a["weak_areas"] != "None":
            recent_weak = a["weak_areas"]
            break

    tips = [
        {
            "border": "#10b981",
            "title_color": "#065f46",
            "title": "1. Celebrate Their Consistency 🔥",
            "desc": f"{_html_escape(str(student_name))} is currently on a <b>{streak}-day active learning streak</b>! Regular positive reinforcement for showing up every day builds strong discipline for technical careers."
        },
        {
            "border": "#4f46e5",
            "title_color": "#3730a3",
            "title": "2. Encourage Hands-On Python Practice 💻",
            "desc": f"The <b>Curriculum & Tracks</b> includes editable Python examples and study notes. Ask {_html_escape(str(student_name))} to explain an example they have been reviewing."
        },
        {
            "border": "#f59e0b",
            "title_color": "#92400e",
            "title": "3. Support Target Weak Areas 🎯",
            "desc": f"Recent quiz diagnostics suggest reinforcing fundamentals in <i>{_html_escape(str(recent_weak))}</i>. Encourage taking another short 3-question diagnostic quiz under <b>Diagnostic Quizzes</b>."
        }
    ]

    for tip in tips:
        st.markdown(f"""<div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 18px; border-left: 4px solid {tip['border']}; margin-bottom: 14px; box-shadow: 0 1px 4px rgba(0,0,0,0.02);">
<h5 style="margin: 0 0 6px 0; color: {tip['title_color']}; font-weight: 700;">{tip['title']}</h5>
<p style="margin: 0; color: #475569; font-size: 0.9rem; line-height: 1.5;">{tip['desc']}</p>
</div>""", unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB 5: ENCOURAGEMENT NOTES
# -------------------------------------------------------------
with tab_notes:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Send an Encouraging Note to Your Child</h4>", unsafe_allow_html=True)
    st.markdown(f"<p style='color: #64748b; font-size: 0.9rem;'>Notes sent here will be displayed directly on {_html_escape(str(student_name))}'s main dashboard as a motivational banner!</p>", unsafe_allow_html=True)

    with st.form("parent_note_form", clear_on_submit=True):
        p_name = st.text_input("Your Name / Relationship", value=parent_user.get("parent_name", "Mom & Dad"))
        p_msg = st.text_area("Encouraging Message", placeholder="Write something inspiring (e.g. So proud of your 5-day streak! Keep up the great work on Python!)", height=90)
        submitted = st.form_submit_button("💌 Post Encouragement Note", use_container_width=True, type="primary")

        if submitted:
            if p_name.strip() and p_msg.strip():
                save_parent_note(student_id, p_name.strip(), p_msg.strip())
                st.success(f"Message posted! {student_name} will see your note on their dashboard.")
                st.rerun()
            else:
                st.warning("Please provide your name and a brief message.")

    st.markdown("<h5 style='color: #0f172a; font-weight: 700; margin-top: 20px;'>Previous Notes Sent:</h5>", unsafe_allow_html=True)
    if not parent_notes:
        st.info("No encouragement notes sent yet.")
    else:
        for note in parent_notes:
            st.markdown(f"""
            <div style="background: #fdf4ff; border: 1px solid #f0abfc; border-radius: 12px; padding: 14px 18px; margin-bottom: 10px;">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                    <b style="color: #86198f;">From: {_html_escape(str(note['parent_name']))}</b>
                    <span style="color: #a21caf; font-size: 0.8rem;">{note.get('created_at', '')[:16]}</span>
                </div>
                <div style="color: #4a044e; font-size: 0.92rem; font-style: italic;">
                    "{_html_escape(str(note['message']))}"
                </div>
            </div>
            """, unsafe_allow_html=True)

# -------------------------------------------------------------
# DOWNLOAD FORMAL REPORT CARD
# -------------------------------------------------------------
st.markdown("<hr style='margin: 28px 0; border: none; border-top: 1px solid #e2e8f0;'>", unsafe_allow_html=True)
st.markdown("<h5 style='color: #0f172a; font-weight: 700;'>📄 Download Official Progress Report</h5>", unsafe_allow_html=True)

from utils.progress_report_pdf import build_progress_report_pdf

report_pdf = build_progress_report_pdf(
    guardian_name=parent_user.get("parent_name", "Guardian"),
    student=selected_student,
    enrollments=enrollments,
    assessments=assessments,
    academic_health=academic_health,
    health_label=health_label,
    avg_assessment_score=avg_assessment_score,
    total_completed_lessons=total_completed_lessons,
    streak=streak,
    xp=xp,
    chat_message_count=len(chat_history),
)

st.download_button(
    label=f"📥 Download {student_name}'s Progress Report (PDF)",
    data=report_pdf,
    file_name=f"LearnAI_Student_Progress_Report_{datetime.now().strftime('%Y%m%d')}.pdf",
    mime="application/pdf",
    type="secondary"
)
