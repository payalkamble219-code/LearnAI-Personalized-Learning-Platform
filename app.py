import time

import streamlit as st

import database.data as db
from utils.auth_bridge import auth_bridge_component
from utils.session_roles import clear_other_role_sessions
from utils.session_token import validate_portal_token
from utils.deployment_checks import validate_deployment_config

st.set_page_config(page_title="LearnAI – AI Learning Platform", page_icon="📚", layout="wide")

# Fail fast before authentication or database access when a public PostgreSQL
# deployment is missing required connection or session-secret configuration.
validate_deployment_config()

from database.maintenance import maintenance_mode

if maintenance_mode():
    st.warning(
        "🚧 **Maintenance mode is active.** You can browse courses and "
        "learning content, but changes are temporarily disabled."
    )
    # Ephemeral filesystems (e.g. Streamlit Cloud) can boot with an
    # uninitialized database. Rendering any page would call create_tables()
    # and crash, so show a maintenance-only landing page instead. All DB
    # access below (auth bridge, session checks) is skipped entirely.
    import sys as _sys

    print(f"[maintenance-probe] backend={db._db_backend()}", file=_sys.stderr)
    try:
        _schema_ready = db.maintenance_schema_present()
    except Exception as _probe_error:
        # Diagnostic only: surface the failure class + sanitized message to
        # the server logs (Cloud "logs" view) so the Neon connectivity issue
        # can be identified. Never log secrets: anything shaped like a
        # scheme://user:pass@host DSN is redacted before printing.
        import re as _re
        import sys as _sys

        _safe_msg = _re.sub(r"://\S+", "://***", str(_probe_error))[:200]
        print(
            f"[maintenance-probe] {type(_probe_error).__name__}: {_safe_msg}",
            file=_sys.stderr,
        )
        _schema_ready = False
    else:
        if not _schema_ready:
            # Clean False (no exception): the probe ran but found an
            # uninitialized database — distinguishes SQLite/empty-DB from a
            # swallowed PG connection error in the Cloud logs.
            import sys as _sys

            print(
                "[maintenance-probe] schema probe returned False "
                "(no exception)",
                file=_sys.stderr,
            )
    if not _schema_ready:
        st.title("LearnAI")
        st.info(
            "🚧 **LearnAI is temporarily under maintenance.**\n\n"
            "The service will be back shortly. Please check back later."
        )
        st.stop()

if "logged_in" not in st.session_state:
    st.session_state["logged_in"] = False
if "user" not in st.session_state:
    st.session_state["user"] = None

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


# --- Auth session bridge: restore the student session after a full page
# reload or browser restart. The bridge component keeps a signed, expiring
# token (utils.session_token) in localStorage; all learning/exam state is
# already server-side, so restoration only needs the identity.
_auth_bridge_clear = bool(st.session_state.pop("_auth_bridge_clear", False))
_auth_bridge_val = auth_bridge_component(
    key="learnai_auth_bridge",
    token=st.session_state.get("auth_token") or "",
    clear=_auth_bridge_clear,
)
if isinstance(_auth_bridge_val, dict):
    _restored = validate_portal_token(_auth_bridge_val.get("token"))
    if _restored:
        _role = _restored["role"]
        if (
            _role == "student"
            and not st.session_state["logged_in"]
        ):
            _restored_uid = _restored["id"]
            _restored_student = db.get_student_by_id(_restored_uid)
            if _restored_student:
                st.session_state["logged_in"] = True
                st.session_state["user"] = _restored_student
                st.session_state["auth_token"] = _auth_bridge_val["token"]
        elif (
            _role == "teacher"
            and not st.session_state.get("teacher_logged_in")
        ):
            _restored_teacher = db.get_teacher_by_id(_restored["id"])
            if _restored_teacher:
                st.session_state["teacher_logged_in"] = True
                st.session_state["teacher_user"] = _restored_teacher
                st.session_state["auth_token"] = _auth_bridge_val["token"]
        elif (
            _role == "parent"
            and not st.session_state.get("parent_logged_in")
        ):
            _restored_parent, _restored_child = db.get_parent_session_by_id(
                _restored["id"])
            if (
                _restored_parent
                and _restored_child
                and db.is_parent_authorized_for_student(
                    _restored_parent["id"], _restored_child["id"])
            ):
                st.session_state["parent_logged_in"] = True
                st.session_state["parent_user"] = _restored_parent
                st.session_state["parent_student"] = _restored_child
                st.session_state["auth_token"] = _auth_bridge_val["token"]
        elif (
            _role == "admin"
            and not st.session_state.get("admin_session")
        ):
            _restored_admin = _restored["sess"]
            if db.is_admin_session_valid(_restored_admin):
                st.session_state["admin_session"] = _restored_admin
                st.session_state["admin_last_activity"] = int(time.time())
                st.session_state["auth_token"] = _auth_bridge_val["token"]

# Keep auth before the logged-in gate so a signed session can be restored
# before app.py decides whether the authentication portal should render.
if not st.session_state["logged_in"]:
    student_authenticated = False
else:
    student_authenticated = bool(st.session_state.get("user"))

# Admin session validation and inactivity timeout. All admin pages rely on
# this check; do not trust the session alone.
ADMIN_INACTIVITY_TIMEOUT_SECONDS = 1800  # 30 minutes
admin_authenticated = False
admin_session = st.session_state.get("admin_session")
if admin_session:
    if db.is_admin_session_valid(admin_session):
        admin_authenticated = True
    else:
        st.session_state.pop("admin_session", None)
        st.session_state.pop("admin_last_activity", None)
        admin_session = None

if admin_session:
    last_activity = st.session_state.get("admin_last_activity", admin_session["issued_at"])
    if time.time() - last_activity > ADMIN_INACTIVITY_TIMEOUT_SECONDS:
        st.session_state.pop("admin_session", None)
        st.session_state.pop("admin_last_activity", None)
        admin_authenticated = False
        st.warning("⏱️ Your admin session expired due to inactivity. Please sign in again.")
    else:
        st.session_state["admin_last_activity"] = int(time.time())
        admin_authenticated = True

# Role precedence for navigation. Server-side page guards remain authoritative;
# this only decides which sidebar the current session is allowed to see.
teacher_session_valid = bool(
    st.session_state.get("teacher_logged_in")
    and isinstance(st.session_state.get("teacher_user"), dict)
    and st.session_state["teacher_user"].get("id") is not None
)
parent_session_valid = bool(
    st.session_state.get("parent_logged_in")
    and isinstance(st.session_state.get("parent_user"), dict)
    and st.session_state["parent_user"].get("id") is not None
)
student_session_valid = student_authenticated

active_role = None
if admin_authenticated:
    active_role = "admin"
elif teacher_session_valid:
    active_role = "teacher"
elif parent_session_valid:
    active_role = "parent"
elif student_session_valid:
    active_role = "student"

if active_role:
    clear_other_role_sessions(st.session_state, active_role)

# ---------------------------------------------------------------------------
# PUBLIC / AUTH PAGES
# ---------------------------------------------------------------------------
home_page = st.Page("views/home.py", title="Home", icon="🏠", default=True)
teacher_sign_in_page = st.Page(
    "views/teacher_portal.py", title="Teacher Sign In", icon="👨‍🏫",
    url_path="teacher-sign-in",
)
final_exams_public_page = st.Page(
    "views/teacher_exams.py", title="Final Examinations", icon="📝",
    url_path="final-examinations",
)
parent_sign_in_page = st.Page(
    "views/parent_portal.py", title="Parent Sign In", icon="👪",
    url_path="parent-sign-in",
)
verify_page = st.Page(
    "views/verify_certificate.py", title="Verify Certificate", icon="🔍",
    url_path="verify-certificate",
)
student_sign_in_page = st.Page(
    "views/login.py", title="Student Sign In", icon="🔐", url_path="sign-in"
)
create_account_page = st.Page(
    "views/register.py", title="Create Account", icon="📝", url_path="create-account"
)

# Admin sign-in is only for unauthenticated users. Authenticated admins get the
# Admin Portal directly.
if admin_authenticated:
    admin_pages = [
        st.Page("views/admin_portal.py", title="Admin Portal", icon="🛡️", url_path="admin-portal"),
    ]
else:
    admin_pages = [
        st.Page("views/admin_login.py", title="Admin Sign In", icon="🛡️", url_path="admin-sign-in"),
    ]

auth_pages = [
    home_page,
    teacher_sign_in_page,
    final_exams_public_page,
    parent_sign_in_page,
    verify_page,
    student_sign_in_page,
    create_account_page,
    *admin_pages,
]

# ---------------------------------------------------------------------------
# ROLE-ISOLATED WORKSPACES
# ---------------------------------------------------------------------------
student_pages = [
    st.Page("views/dashboard.py", title="Dashboard", icon="📊", default=True),
    st.Page("views/courses.py", title="Curriculum & Tracks", icon="📚"),
    st.Page("views/certificates.py", title="Certificates & Honors", icon="🏆"),
    st.Page("views/assignments_gamification.py", title="Assignments & Leaderboard", icon="🎯"),
    st.Page("views/ai_tutor.py", title="AI Tutor Assistant", icon="🤖"),
    st.Page("views/voice_tutor.py", title="Voice Tutor", icon="🎙️"),
    st.Page("views/code_reviewer.py", title="AI Code Reviewer", icon="💻"),
    st.Page("views/assessments.py", title="Diagnostic Quizzes", icon="📝"),
    st.Page("views/analytics.py", title="Analytics & Progress", icon="📈"),
    st.Page("views/remedial.py", title="Remedial Learning", icon="🩹"),
    st.Page("views/profile.py", title="Profile & Badges", icon="👤"),
    st.Page("views/final_exams.py", title="Final Examinations", icon="📝"),
]

teacher_pages = [
    st.Page("views/teacher_portal.py", title="Teacher Dashboard", icon="📊", default=True),
    st.Page("views/teacher_students.py", title="My Students / Student Roster", icon="👥"),
    st.Page("views/teacher_courses.py", title="My Courses", icon="📚"),
    st.Page("views/teacher_assignments.py", title="Assignments & Practice Papers", icon="📝"),
    st.Page("views/teacher_exams.py", title="Final Exam Management", icon="📝"),
    st.Page("views/teacher_exam_results.py", title="Exam Evaluation & Results", icon="📋"),
    st.Page("views/teacher_certificates.py", title="Certificates Approval", icon="🏆"),
    st.Page("views/teacher_progress.py", title="Student Progress & Analytics", icon="📈"),
    st.Page("views/teacher_notifications.py", title="Notifications", icon="🔔"),
    st.Page("views/teacher_profile.py", title="My Profile", icon="👤"),
    st.Page("views/sign_out.py", title="Sign Out", icon="🚪"),
]

parent_pages = [
    st.Page("views/parent_portal.py", title="Parent Dashboard", icon="📊", default=True),
    st.Page("views/parent_children.py", title="Linked Children", icon="👨‍👩‍👧"),
    st.Page("views/parent_progress.py", title="Child Learning Progress", icon="📈"),
    st.Page("views/parent_quizzes.py", title="Quiz & Assessment Results", icon="📝"),
    st.Page("views/parent_exams.py", title="Final Exam Results", icon="🏆"),
    st.Page("views/parent_activity.py", title="Learning Activity", icon="🕒"),
    st.Page("views/parent_notifications.py", title="Notifications", icon="🔔"),
    st.Page("views/parent_profile.py", title="My Profile", icon="👤"),
    st.Page("views/sign_out.py", title="Sign Out", icon="🚪"),
]

platform_pages = auth_pages

if active_role == "admin":
    platform_pages = admin_pages
elif active_role == "teacher":
    platform_pages = teacher_pages
elif active_role == "parent":
    platform_pages = parent_pages
elif student_session_valid:
    # A student must never see teacher/parent/admin navigation, even via a
    # stale session or a hand-crafted URL. Direct URLs still hit each page's
    # own server-side guard.
    platform_pages = student_pages

pg = st.navigation(platform_pages)
pg.run()
