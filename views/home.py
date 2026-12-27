import base64
import os

import streamlit as st
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from database.data import get_featured_courses

apply_custom_theme()
render_sidebar_header()

# Public landing page uses full width — hide the sidebar only here.
st.markdown("""
<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapseButton"] {
    display: none !important;
}
</style>
""", unsafe_allow_html=True)

ROYAL = "#1d4ed8"
TURQ = "#14b8a6"
INK = "#0f172a"
MUTED = "#475569"

# ============================================================
# SECTION 1 — HERO
# ============================================================
PHOTO_PATH = "assets/images/payal_home.jpeg"
photo_exists = os.path.exists(PHOTO_PATH)


@st.cache_data(show_spinner=False)
def _hero_photo_data_uri(path: str) -> str:
    """Encode the static hero photo once; the file never changes per user."""
    with open(path, "rb") as _f:
        _b64 = base64.b64encode(_f.read()).decode()
    _ext = os.path.splitext(path)[1].lstrip(".").lower() or "png"
    return f"data:image/{_ext};base64,{_b64}"


if photo_exists:
    photo_img = (
        f"<img src='{_hero_photo_data_uri(PHOTO_PATH)}' alt='Portrait' "
        "style='width:100%;height:100%;object-fit:cover;object-position:center 25%;'>"
    )
else:
    photo_img = (
        "<div style='width:100%;height:100%;display:flex;align-items:center;"
        "justify-content:center;background:#e0f2fe;color:#0369a1;"
        "font-size:2.6rem;font-weight:800;'>AI</div>"
    )

hero_right = f"""
<div class="hero-photo-wrap" style="position:relative;width:170px;height:170px;
    margin:0 auto;border-radius:50%;overflow:hidden;
    border:5px solid #ffffff;box-shadow:0 12px 30px rgba(29,78,216,0.20);">
    {photo_img}
</div>
<style>
@media (max-width: 640px) {{
    .hero-photo-wrap {{ width:150px !important; height:150px !important; }}
    .hero-text {{ min-width: 0 !important; }}
    .hero-container {{ padding: 24px 18px !important; }}
}}
</style>
"""

st.markdown(f"""
<div class="hero-container" style="background:#ffffff;border:1px solid #e2e8f0;
    box-shadow:0 4px 20px rgba(15,23,42,0.05);display:flex;align-items:center;
    justify-content:space-between;gap:32px;flex-wrap:wrap;padding:44px 40px;">
    <div class="hero-text" style="flex:1;min-width:300px;">
        <div style="margin-bottom:16px;">
            <span class="badge" style="background:#eff6ff;color:{ROYAL};border:1px solid #bfdbfe;">
                ✨ AI-Powered Learning</span>
        </div>
        <h1 style="font-size:2.7rem;font-weight:800;line-height:1.12;margin-bottom:10px;color:{INK};">
            LearnAI Academy
        </h1>
        <p style="font-size:1.25rem;font-weight:700;color:{ROYAL};margin-bottom:14px;">
            Your Future. Your Learning. Your Way.
        </p>
        <p style="font-size:1.05rem;color:{MUTED};max-width:600px;line-height:1.65;margin-bottom:28px;">
            Personalized learning powered by AI. Explore courses, build your skills
            and achieve your goals.
        </p>
    </div>
    <div style="flex-shrink:0;">{hero_right}</div>
</div>
""", unsafe_allow_html=True)

col_start, col_signin = st.columns([1.2, 1.2])
with col_start:
    if st.button("🚀 Get Started Free", use_container_width=True, key="home_get_started"):
        st.session_state["nav_target"] = "register"
        st.switch_page("views/register.py")
with col_signin:
    if st.button("🔐 Sign In", use_container_width=True, type="secondary", key="home_sign_in"):
        st.session_state["nav_target"] = "login"
        st.switch_page("views/login.py")

# ============================================================
# SECTION 2 — BUILT FOR EVERY LEARNING ROLE (informational)
# ============================================================
st.markdown("<div style='height:30px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color:#0f172a;font-weight:800;'>👥 Built for Every Learning Role</h3>", unsafe_allow_html=True)
roles = [
    ("🎓", "Student", "#1d4ed8", "#eff6ff", "#bfdbfe",
     ["Explore structured courses", "Practise with quizzes and assignments", "Use AI learning tools", "Track your progress"]),
    ("👨‍🏫", "Teacher", "#059669", "#ecfdf5", "#a7f3d0",
     ["Manage courses and assignments", "Create question papers", "Review and grade student work"]),
    ("👨‍👩‍👧", "Parent", "#7c3aed", "#f5f3ff", "#ddd6fe",
     ["View your child's progress", "Follow assessments and activity", "Send encouragement notes"]),
]
rcols = st.columns(3)
for col, (icon, title, accent, bg, border, bullets) in zip(rcols, roles):
    with col:
        items = "".join(f"<li style='margin-bottom:6px;'>{b}</li>" for b in bullets)
        st.markdown(f"""
        <div class="learnai-card" style="border-top:4px solid {accent};background:{bg};
            border-left:1px solid {border};border-right:1px solid {border};
            border-bottom:1px solid {border};height:100%;">
            <div style="font-size:30px;margin-bottom:8px;">{icon}</div>
            <h4 style="margin-bottom:10px;color:{INK};font-weight:800;">{title}</h4>
            <ul style="color:{MUTED};font-size:0.87rem;line-height:1.5;margin:0;padding-left:18px;">
                {items}
            </ul>
        </div>
        """, unsafe_allow_html=True)

# Portal access buttons (existing destinations preserved)
st.markdown("<div style='height:16px;'></div>", unsafe_allow_html=True)
p1, p2, p3 = st.columns(3)
with p1:
    if st.button("🎓 Open Student Portal", use_container_width=True, type="secondary", key="home_student_portal"):
        st.switch_page("views/login.py")
with p2:
    if st.button("👨‍🏫 Open Teacher Portal", use_container_width=True, type="secondary", key="home_teacher_portal"):
        st.switch_page("views/teacher_portal.py")
with p3:
    if st.button("👨‍👩‍👧 Open Parent Portal", use_container_width=True, type="secondary", key="home_parent_portal"):
        st.switch_page("views/parent_portal.py")

# More menu — public nav preserved, admin stays sign-in only
with st.expander("More options", expanded=False):
    mc1, mc2, mc3 = st.columns(3)
    with mc1:
        if st.button("📝 Create Account", use_container_width=True, key="home_create_account"):
            st.session_state["nav_target"] = "register"
            st.switch_page("views/register.py")
    with mc2:
        if st.button("🎓 Verify Certificate", use_container_width=True, type="secondary", key="home_verify_cert"):
            st.switch_page("views/certificates.py")
    with mc3:
        if st.button("🛡️ Admin Sign In", use_container_width=True, type="secondary", key="home_admin_signin"):
            st.switch_page("views/admin_login.py")

# ============================================================
# SECTION 3 — FEATURED LEARNING TRACKS (live data)
# ============================================================
st.markdown("<div style='height:30px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color:#0f172a;font-weight:800;'>📚 Featured Learning Tracks</h3>", unsafe_allow_html=True)
st.markdown(
    f"<p style='color:{MUTED};font-size:0.95rem;margin-top:4px;margin-bottom:18px;'>"
    "Explore structured courses designed to take you from fundamentals to AI mastery.</p>",
    unsafe_allow_html=True,
)
courses = get_featured_courses()

if not courses:
    st.info("Courses will appear here once published.")
else:
    rows = [courses[i:i + 3] for i in range(0, len(courses), 3)]
    for row in rows:
        n = len(row)
        side = (3 - n) / 2 if n < 3 else 0
        spec = ([side] if side else []) + [1] * n + ([side] if side else [])
        c_cols = st.columns(spec)
        offset = 1 if side else 0
        for idx, course in enumerate(row):
            with c_cols[offset + idx]:
                st.markdown(f"""
                <div class="learnai-card" style="min-height:260px;display:flex;flex-direction:column;justify-content:space-between;">
                    <div>
                        <div style="font-size:32px;margin-bottom:8px;">{course['icon']}</div>
                        <div style="margin-bottom:8px;">
                            <span class="badge badge-primary">{course['level']}</span>
                            <span class="badge badge-warning" style="margin-left:4px;">{course['category']}</span>
                        </div>
                        <h4 style="font-size:1.1rem;margin-bottom:8px;color:{INK};font-weight:700;">{course['title']}</h4>
                        <p style="color:{MUTED};font-size:0.88rem;line-height:1.5;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;">
                            {course['description']}
                        </p>
                    </div>
                    <div style="margin-top:14px;font-size:0.85rem;color:{ROYAL};font-weight:700;">
                        ⏱️ {course['duration']}
                    </div>
                </div>
                """, unsafe_allow_html=True)

# ============================================================
# SECTION 4 — AI-POWERED LEARNING TOOLS (7 existing features)
# ============================================================
st.markdown("<div style='height:30px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color:#0f172a;font-weight:800;'>🤖 AI-Powered Learning Tools</h3>", unsafe_allow_html=True)
st.markdown(
    f"<p style='color:{MUTED};font-size:0.95rem;margin-top:4px;margin-bottom:18px;'>"
    "A complete toolkit to learn, practise and verify your AI skills.</p>",
    unsafe_allow_html=True,
)
features = [
    ("🤖", "AI Tutor Assistant", "24/7 conversational help for concepts, code and explanations."),
    ("🎙️", "Voice Tutor", "Speak your questions aloud or practice spoken English."),
    ("🧑‍💻", "AI Code Reviewer", "Get instant static feedback on your code — safely reviewed, never executed."),
    ("🧠", "Diagnostic Quizzes", "Adaptive quizzes that measure mastery and reveal weak areas."),
    ("🏆", "Assignments & Leaderboard", "Practical assignments, XP rewards and peer rankings."),
    ("📈", "Analytics & Progress", "Visual insights into your learning velocity and health."),
    ("🎓", "Certificates & Honors", "SHA256-verified digital certificates on completion."),
]
rows = [features[i:i + 4] for i in range(0, len(features), 4)]
for row in rows:
    n = len(row)
    side = (4 - n) / 2 if n < 4 else 0
    spec = ([side] if side else []) + [1] * n + ([side] if side else [])
    fcols = st.columns(spec)
    offset = 1 if side else 0
    for idx, (icon, title, desc) in enumerate(row):
        with fcols[offset + idx]:
            st.markdown(f"""
            <div class="learnai-card" style="height:100%;min-height:150px;">
                <div style="font-size:30px;margin-bottom:10px;">{icon}</div>
                <h4 style="margin-bottom:8px;color:{INK};font-weight:700;">{title}</h4>
                <p style="color:{MUTED};font-size:0.87rem;line-height:1.5;margin:0;">{desc}</p>
            </div>
            """, unsafe_allow_html=True)

# ============================================================
# SECTION 5 — HOW LEARNAI WORKS (3 steps)
# ============================================================
st.markdown("<div style='height:30px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color:#0f172a;font-weight:800;'>🧭 How LearnAI Works</h3>", unsafe_allow_html=True)
s1, s2, s3 = st.columns(3)
steps = [
    ("🔍", "01 — Diagnose", "Diagnostic quizzes and analytics pinpoint your strengths and knowledge gaps."),
    ("📖", "02 — Learn", "Work through structured courses with examples, AI tutoring and hands-on practice."),
    ("🏅", "03 — Master", "Assignments, question papers and certificates track and verify your progress."),
]
for col, (icon, title, desc) in zip((s1, s2, s3), steps):
    with col:
        st.markdown(f"""
        <div class="learnai-card" style="text-align:center;height:100%;">
            <div style="font-size:26px;margin-bottom:6px;">{icon}</div>
            <div style="font-size:1.05rem;font-weight:800;color:{ROYAL};margin-bottom:8px;">{title}</div>
            <p style="color:{MUTED};font-size:0.87rem;line-height:1.55;margin:0;">{desc}</p>
        </div>
        """, unsafe_allow_html=True)

# ============================================================
# SECTION 6 — FOOTER
# ============================================================
st.markdown(f"""
<div style="text-align:center;margin-top:44px;padding:24px;color:{MUTED};font-size:0.88rem;border-top:1px solid #e2e8f0;">
    🎓 <b>LearnAI Academy</b> • Personalized learning powered by AI • © 2026 All Rights Reserved
</div>
""", unsafe_allow_html=True)
