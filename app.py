import streamlit as st
import importlib
import time
import database.data as db

# Always ensure database module is fresh and tables synchronized
importlib.reload(db)
db.create_tables()

# Drop sensitive registration widget values before rendering a new page after verification.
if st.session_state.pop("clear_registration_fields", False):
    for key in (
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
    ):
        st.session_state.pop(key, None)

# Session State Initialization
if "logged_in" not in st.session_state:
    st.session_state["logged_in"] = False

if "user" not in st.session_state:
    st.session_state["user"] = None

# Configure Platform Window
st.set_page_config(
    page_title="LearnAI - Personalized Learning Platform",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.logo("assets/logo.svg", size="large")

# Build Navigation Structure
admin_session = st.session_state.get("admin_session")
admin_last_activity = st.session_state.get(
    "admin_last_activity",
    admin_session.get("issued_at") if isinstance(admin_session, dict) else None,
)
admin_authenticated = (
    db.is_admin_session_valid(admin_session)
    and type(admin_last_activity) is int
    and 0 <= time.time() - admin_last_activity < 30 * 60
)
if admin_session is not None and not admin_authenticated:
    db.logout_admin(st.session_state)

if not st.session_state["logged_in"]:
    has_pending_registration = bool(st.session_state.get("pending_registration"))
    auth_pages = [
        st.Page(
            "views/home.py",
            title="Home",
            icon="🏠",
            default=not has_pending_registration and not admin_authenticated,
        ),
        st.Page("views/teacher_portal.py", title="Teachers Portal", icon="👨‍🏫"),
        st.Page("views/teacher_exams.py", title="Final Examinations", icon="📝"),
        st.Page("views/parent_portal.py", title="Parents Portal", icon="👨‍👩‍👧"),
        st.Page("views/certificates.py", title="Verify Certificate", icon="🎓"),
        st.Page("views/login.py", title="Sign In", icon="🔐"),
        st.Page("views/register.py", title="Create Account", icon="📝", default=has_pending_registration),
    ]
    if not admin_authenticated:
        auth_pages.append(
            st.Page("views/admin_login.py", title="Admin Sign In", icon="🔐")
        )
    else:
        auth_pages.append(
            st.Page(
                "views/admin_portal.py",
                title="Admin Portal",
                icon="🛡️",
                default=True,
            )
        )

    nav = st.navigation({
        "Navigation": auth_pages
    })
else:
    platform_pages = [
        st.Page("views/dashboard.py", title="Dashboard", icon="📊", default=True),
        st.Page("views/courses.py", title="Curriculum & Tracks", icon="📚"),
        st.Page("views/certificates.py", title="Certificates & Honors", icon="🎓"),
        st.Page("views/assignments_gamification.py", title="Assignments & Leaderboard", icon="🏆"),
        st.Page("views/ai_tutor.py", title="AI Tutor Assistant", icon="🤖"),
        st.Page("views/voice_tutor.py", title="Voice Tutor", icon="🎙️"),
        st.Page("views/code_reviewer.py", title="AI Code Reviewer", icon="🧑‍💻"),
        st.Page("views/assessments.py", title="Diagnostic Quizzes", icon="🧠"),
        st.Page("views/analytics.py", title="Analytics & Progress", icon="📈"),
        st.Page("views/remedial.py", title="Remedial Learning", icon="🩹"),
        st.Page("views/profile.py", title="Profile & Badges", icon="👤"),
        st.Page("views/teacher_portal.py", title="Teachers Portal", icon="👨‍🏫"),
        st.Page("views/teacher_exams.py", title="Final Examinations", icon="📝"),
        st.Page("views/parent_portal.py", title="Parents Portal", icon="👨‍👩‍👧"),
    ]
    if not admin_authenticated:
        platform_pages.append(
            st.Page("views/admin_login.py", title="Admin Sign In", icon="🔐")
        )
    else:
        platform_pages.append(
            st.Page("views/admin_portal.py", title="Admin Portal", icon="🛡️")
        )

    nav = st.navigation({
        "Student Workspace": platform_pages
    })

# Run the selected page view
nav.run()