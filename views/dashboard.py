import streamlit as st
import importlib
from html import escape as _html_escape
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.formatting import fmt_marks
import database.data as db

if not hasattr(db, "get_latest_parent_note"):
    importlib.reload(db)

get_student_by_id = db.get_student_by_id
get_student_enrollments = db.get_student_enrollments
get_student_assessments = db.get_student_assessments
get_student_recommendations = db.get_student_recommendations
get_latest_parent_note = getattr(db, "get_latest_parent_note", lambda sid: None)
get_student_certificates = getattr(db, "get_student_certificates", lambda sid: [])
get_student_notifications = getattr(db, "get_student_notifications", lambda sid, limit=50: [])
get_unread_notification_count = getattr(db, "get_unread_notification_count", lambda sid: 0)
mark_notification_read = getattr(db, "mark_notification_read", lambda nid, sid: False)
mark_all_notifications_read = getattr(db, "mark_all_notifications_read", lambda sid: 0)
get_student_final_exam_overview = getattr(
    db, "get_student_final_exam_overview", lambda sid: [])

apply_custom_theme()
render_sidebar_header()

# Authentication Guard
if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to access your personal dashboard.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

# Refresh student data from DB
user_id = st.session_state["user"]["id"]
student = get_student_by_id(user_id) or st.session_state["user"]
st.session_state["user"] = student

enrollments = get_student_enrollments(user_id)
assessments = get_student_assessments(user_id)
recommendations = get_student_recommendations(user_id)
certs = get_student_certificates(user_id)

# Compute metrics
enrolled_count = len(enrollments)
total_completed_mods = sum(len(e["completed_modules"]) for e in enrollments)
avg_score = (
    round(sum(a["percentage"] for a in assessments) / len(assessments), 1)
    if assessments else 0
)

# Header Banner (Light Theme)
st.markdown(f"""
<div class="hero-container" style="padding: 28px 24px;">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 16px;">
        <div>
            <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 6px;">
                <span style="font-size: 28px;">{_html_escape(str(student.get('avatar', '🎓')))}</span>
                <h2 style="font-size: 1.9rem; font-weight: 800; margin: 0; color: #0f172a;">
                    Welcome back, {_html_escape(str(student['name']))}!
                </h2>
            </div>
            <p style="color: #475569; font-size: 0.95rem; margin: 0;">
                Goal: <b style="color: #4f46e5;">{_html_escape(str(student.get('goal', 'Master AI')))}</b> • Skill Track: <b style="color: #059669;">{_html_escape(str(student.get('skill_level', 'Beginner')))}</b>
            </p>
        </div>
        <div style="display: flex; gap: 12px;">
            <div style="background: #ffffff; padding: 10px 18px; border-radius: 14px; border: 1px solid #e2e8f0; text-align: center; box-shadow: 0 2px 6px rgba(0,0,0,0.04);">
                <div style="font-size: 1.25rem; font-weight: 800; color: #d97706;">🔥 {student.get('streak_days', 3)} Days</div>
                <div style="font-size: 0.72rem; color: #64748b; font-weight: 700;">ACTIVE STREAK</div>
            </div>
            <div style="background: #ffffff; padding: 10px 18px; border-radius: 14px; border: 1px solid #e2e8f0; text-align: center; box-shadow: 0 2px 6px rgba(0,0,0,0.04);">
                <div style="font-size: 1.25rem; font-weight: 800; color: #4f46e5;">⚡ {student.get('xp_points', 150)} XP</div>
                <div style="font-size: 0.72rem; color: #64748b; font-weight: 700;">TOTAL POINTS</div>
            </div>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# -------------------------------------------------------------
# NOTIFICATION CENTER (bell + panel)
# -------------------------------------------------------------
unread_count = get_unread_notification_count(user_id)
_bell_col1, _bell_col2 = st.columns([6, 1])
with _bell_col2:
    bell_label = f"🔔 {unread_count}" if unread_count else "🔔"
    if st.button(bell_label, key="notif_bell", use_container_width=True,
                 help="Notifications"):
        st.session_state["notif_panel_open"] = not st.session_state.get("notif_panel_open", False)
        st.rerun()

if st.session_state.get("notif_panel_open"):
    notifications = get_student_notifications(user_id, limit=50)
    hdr_left, hdr_right = st.columns([5, 1])
    with hdr_left:
        badge_md = f" ` {unread_count} new`" if unread_count else ""
        st.markdown(f"🔔 **Notifications**{badge_md}")
    with hdr_right:
        if notifications and unread_count:
            if st.button("Mark all read", key="notif_mark_all",
                         type="secondary", use_container_width=True):
                mark_all_notifications_read(user_id)
                st.rerun()

    if not notifications:
        st.markdown(
            "🔕 No notifications yet. Updates from your instructors will appear here."
        )
        st.caption("You'll be notified when instructors publish or grade work.")
    else:
        for n in notifications:
            is_unread = not n["is_read"]
            with st.container(border=True):
                title_md = f"**{n['title']}**"
                if is_unread:
                    title_md += "  ` NEW`"
                st.markdown(title_md)
                st.markdown(
                    f"<div style='font-size:0.85rem;color:#475569;line-height:1.45;'>{_html_escape(str(n['message']))}</div>",
                    unsafe_allow_html=True,
                )
                st.caption(str(n["created_at"])[:16].replace("T", " "))
                btn1, btn2 = st.columns([3, 1])
                with btn1:
                    if n["assignment_id"] or n["paper_id"]:
                        link_label = ("📋 View assignment" if n["assignment_id"]
                                      else "📄 View question paper")
                        if st.button(link_label, key=f"notif_open_{n['id']}",
                                     use_container_width=True):
                            if n["assignment_id"]:
                                st.session_state["open_assignment_id"] = n["assignment_id"]
                            if n["paper_id"]:
                                st.session_state["open_paper_id"] = n["paper_id"]
                            mark_notification_read(n["id"], user_id)
                            st.session_state["notif_panel_open"] = False
                            st.switch_page("views/assignments_gamification.py")
                    elif is_unread:
                        if st.button("Mark as read", key=f"notif_read_{n['id']}",
                                     use_container_width=True):
                            mark_notification_read(n["id"], user_id)
                            st.rerun()
                with btn2:
                    if is_unread:
                        if st.button("✓", key=f"notif_check_{n['id']}",
                                     help="Mark as read", use_container_width=True):
                            mark_notification_read(n["id"], user_id)
                            st.rerun()
            st.markdown("<div style='height:6px;'></div>", unsafe_allow_html=True)

# Display Parent Encouragement Note if present
latest_parent_note = get_latest_parent_note(user_id)
if latest_parent_note:
    st.markdown(f"""
    <div style="background: #fdf4ff; border: 1px solid #f0abfc; border-radius: 14px; padding: 14px 20px; margin: 16px 0; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; box-shadow: 0 2px 6px rgba(0,0,0,0.02);">
        <div style="display: flex; align-items: center; gap: 14px;">
            <span style="font-size: 28px;">💌</span>
            <div>
                <span style="font-weight: 700; color: #86198f; font-size: 0.88rem;">Note from {_html_escape(str(latest_parent_note['parent_name']))}:</span>
                <div style="color: #4a044e; font-size: 0.95rem; font-style: italic; margin-top: 2px;">
                            "{_html_escape(str(latest_parent_note['message']))}"
                </div>
            </div>
        </div>
        <span style="background: #fae8ff; color: #a21caf; border: 1px solid #f0abfc; padding: 4px 10px; border-radius: 12px; font-size: 0.78rem; font-weight: 600;">
            {latest_parent_note.get('created_at', '')[:10]}
        </span>
    </div>
    """, unsafe_allow_html=True)

# Display Certificate Notification if earned
if certs:
    st.markdown(f"""
    <div style="background: linear-gradient(135deg, #fffbeb 0%, #fef3c7 100%); border: 1px solid #fde68a; border-radius: 14px; padding: 14px 20px; margin: 14px 0; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; box-shadow: 0 2px 6px rgba(0,0,0,0.02);">
        <div style="display: flex; align-items: center; gap: 14px;">
            <span style="font-size: 28px;">🎓</span>
            <div>
                <span style="font-weight: 800; color: #92400e; font-size: 0.88rem;">Official Academic Certificate Earned:</span>
                <div style="color: #78350f; font-size: 0.95rem; font-weight: 700; margin-top: 2px;">
                    {certs[0]['course_title']} — <code style="background: #ffffff; padding: 2px 6px; border-radius: 4px; color: #b45309;">{certs[0]['certificate_code']}</code>
                </div>
            </div>
        </div>
        <div>
            <span style="background: #ffffff; color: #d97706; border: 1px solid #fcd34d; padding: 4px 12px; border-radius: 12px; font-size: 0.8rem; font-weight: 700;">
                ⭐ {certs[0]['grade_honors'][:24]}
            </span>
        </div>
    </div>
    """, unsafe_allow_html=True)

# Final Examination status
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>📝 Final Examinations</h3>", unsafe_allow_html=True)
try:
    exam_overview = get_student_final_exam_overview(user_id)
except Exception:
    exam_overview = []

if exam_overview:
    for item in exam_overview:
        paper = item["paper"]
        submission = item["submission"]
        if submission:
            status = (
                f"{submission['status'].replace('_', ' ').title()} "
                f"(attempt {submission['attempt_no']})"
            )
            if submission["status"] == "approved":
                status = (
                    f"Approved — {submission['result']} "
                    f"{fmt_marks(submission['total_awarded'] or 0)}/"
                    f"{fmt_marks(submission['total_max'] or 70)} "
                    f"({fmt_marks(submission['percentage'] or 0)}%)"
                )
        elif paper:
            status = "Eligible" if item["eligible"] else "Locked"
        else:
            status = "Not published"
        with st.container(border=True):
            st.markdown(
                f"**{item['icon']} {item['course_title']}**"
            )
            st.caption(status)
            if paper and item["eligible"] and not submission:
                if st.button(
                    "Open Final Examination",
                    key=f"dashboard_exam_{item['course_id']}",
                    use_container_width=True,
                ):
                    st.session_state["selected_course_id"] = item["course_id"]
                    st.session_state[f"open_final_exam_{item['course_id']}"] = True
                    st.switch_page("views/courses.py")
else:
    st.caption("No published Final Examinations are currently available.")

# 4 Stat Metric Cards
m1, m2, m3, m4 = st.columns(4)

with m1:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num">{enrolled_count}</div>
        <div class="metric-label">Enrolled Tracks</div>
    </div>
    """, unsafe_allow_html=True)

with m2:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num">{total_completed_mods}</div>
        <div class="metric-label">Modules Completed</div>
    </div>
    """, unsafe_allow_html=True)

with m3:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num">{avg_score}%</div>
        <div class="metric-label">Quiz Average</div>
    </div>
    """, unsafe_allow_html=True)

with m4:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num">{len(assessments)}</div>
        <div class="metric-label">Assessments Taken</div>
    </div>
    """, unsafe_allow_html=True)

st.markdown("<div style='height: 24px;'></div>", unsafe_allow_html=True)

# Main Dashboard Content (2 columns)
col_left, col_right = st.columns([1.8, 1.2])

with col_left:
    st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>📚 In-Progress Courses</h3>", unsafe_allow_html=True)

    if enrollments:
        for course in enrollments:
            ctype = course.get("course_type") or ""
            topic_total = course.get("topic_total") or 0
            module_total = course.get("module_total")
            if module_total is None:
                module_total = len(course.get("modules") or [])
            if ctype in ("academic", "skill") and topic_total:
                units_label = (
                    f"{course.get('topic_completed') or 0} of {topic_total} topics"
                )
            elif module_total:
                units_label = (
                    f"{course.get('module_completed', len(course.get('completed_modules') or []))}"
                    f" of {module_total} modules"
                )
            elif topic_total:
                units_label = (
                    f"{course.get('topic_completed') or 0} of {topic_total} topics"
                )
            else:
                units_label = "self-paced"
            st.markdown(f"""
            <div class="learnai-card">
                <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px;">
                    <div>
                        <div style="display: flex; align-items: center; gap: 8px;">
                            <span style="font-size: 26px;">{course['icon']}</span>
                            <h4 style="color: #0f172a; margin: 0; font-weight: 700;">{course['title']}</h4>
                        </div>
                        <div style="color: #64748b; font-size: 0.85rem; margin-top: 4px;">
                            {course['category']} • {course['level']} • {units_label}
                        </div>
                    </div>
                    <span class="badge badge-primary">{course['progress_pct']}% Done</span>
                </div>
            </div>
            """, unsafe_allow_html=True)

            st.progress(course['progress_pct'] / 100.0)

            c_btn1, c_btn2 = st.columns([1, 1.5])
            with c_btn1:
                if st.button("Continue Track →", key=f"resume_btn_{course['id']}", use_container_width=True):
                    st.session_state["selected_course_id"] = course['id']
                    st.switch_page("views/courses.py")
    else:
        st.info("You haven't enrolled in any tracks yet. Explore our curated AI courses!")
        if st.button("Browse Course Catalog"):
            st.switch_page("views/courses.py")

with col_right:
    st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>🤖 Adaptive AI Insights</h3>", unsafe_allow_html=True)

    if recommendations:
        for rec in recommendations[:2]:
            badge_class = "badge-warning" if rec['priority'] == "High" else "badge-primary"
            st.markdown(f"""
            <div class="learnai-card" style="border-left: 4px solid #4f46e5;">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                    <span class="badge {badge_class}">Priority: {rec['priority']}</span>
                    <span style="font-size: 0.78rem; color: #64748b; font-weight: 600;">{rec['category']}</span>
                </div>
                <h5 style="color: #0f172a; margin-bottom: 6px; font-weight: 700;">{rec['title']}</h5>
                <p style="color: #475569; font-size: 0.88rem; line-height: 1.5; margin-bottom: 12px;">
                    {rec['reason']}
                </p>
            </div>
            """, unsafe_allow_html=True)
    else:
        st.markdown("""
        <div class="learnai-card" style="text-align: center; padding: 24px 16px;">
            <div style="font-size: 32px; margin-bottom: 8px;">🎯</div>
            <h5 style="color: #0f172a; margin-bottom: 6px; font-weight: 700;">Discover Your Knowledge Baseline</h5>
            <p style="color: #64748b; font-size: 0.88rem; line-height: 1.4; margin-bottom: 14px;">
                Complete a 3-minute diagnostic quiz so our AI can pinpoint your strengths and tailor future modules.
            </p>
        </div>
        """, unsafe_allow_html=True)
        if st.button("Take AI Diagnostic Quiz 🧠", use_container_width=True):
            st.switch_page("views/assessments.py")

    # Quick Launch Tools
    st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>⚡ Quick Launch</h3>", unsafe_allow_html=True)
    st.markdown('<div id="quicklaunch-marker"></div>', unsafe_allow_html=True)
    q_col1, q_col2, q_col3 = st.columns(3)
    with q_col1:
        if st.button("🤖 AI Tutor", use_container_width=True):
            st.switch_page("views/ai_tutor.py")
    with q_col2:
        if st.button("🧠 Diagnostic Quiz", use_container_width=True, type="secondary"):
            st.switch_page("views/assessments.py")
    with q_col3:
        if st.button("🎓 Certificates", use_container_width=True, type="primary"):
            st.switch_page("views/certificates.py")

    q_col4, q_col5 = st.columns(2)
    with q_col4:
        if st.button("🏆 Quests & Leaderboard", use_container_width=True, type="secondary"):
            st.switch_page("views/assignments_gamification.py")
    with q_col5:
        if st.button("📈 View Analytics", use_container_width=True, type="secondary"):
            st.switch_page("views/analytics.py")
