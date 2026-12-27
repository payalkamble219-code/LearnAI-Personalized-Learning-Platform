import streamlit as st

def apply_custom_theme():
    """Injects high-end, modern LIGHT theme CSS styling for the LearnAI platform."""
    st.markdown("""
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">

    <style>
    /* =========================================================
       1. GLOBAL RESET & TYPOGRAPHY
       ========================================================= */
    html, body, [class*="css"] {
        font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif !important;
        color: #0f172a !important;
    }

    code, pre, [data-testid="stCodeBlock"] {
        font-family: 'JetBrains Mono', monospace !important;
    }

    /* Hide Streamlit top rainbow decoration & default headers */
    [data-testid="stDecoration"] {
        display: none !important;
    }
    header[data-testid="stHeader"] {
        background: transparent !important;
    }
    #MainMenu, footer {
        visibility: hidden !important;
    }

    /* Main Container Padding */
    .block-container {
        padding-top: 1.5rem !important;
        padding-bottom: 3.5rem !important;
        max-width: 1200px !important;
    }

    /* Clean Modern Light Background */
    .stApp {
        background: #f8fafc !important;
        color: #0f172a !important;
    }

    /* =========================================================
       2. CARDS & HERO BANNERS
       ========================================================= */
    .learnai-card {
        background: #ffffff !important;
        border: 1px solid #e2e8f0 !important;
        border-radius: 18px !important;
        padding: 24px !important;
        margin-bottom: 20px !important;
        box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04) !important;
        transition: transform 0.15s ease, box-shadow 0.15s ease, border-color 0.15s ease !important;
    }
    .learnai-card:hover {
        border-color: #cbd5e1 !important;
        box-shadow: 0 8px 20px -3px rgba(15, 23, 42, 0.08) !important;
    }

    .hero-container {
        background: linear-gradient(135deg, #eef2ff 0%, #f5f3ff 100%) !important;
        border: 1px solid #e0e7ff !important;
        border-radius: 20px !important;
        padding: 30px 28px !important;
        margin-bottom: 26px !important;
        box-shadow: 0 4px 16px -2px rgba(99, 102, 241, 0.08) !important;
    }
    .hero-container h1, .hero-container h2 {
        color: #0f172a !important;
        font-weight: 800 !important;
    }

    /* Stat Metric Box */
    .metric-box {
        background: #ffffff !important;
        border: 1px solid #e2e8f0 !important;
        border-radius: 16px !important;
        padding: 20px 16px !important;
        text-align: center !important;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04) !important;
        transition: all 0.15s ease !important;
    }
    .metric-box:hover {
        transform: translateY(-2px) !important;
        border-color: #a5b4fc !important;
        box-shadow: 0 8px 18px -3px rgba(99, 102, 241, 0.12) !important;
    }
    .metric-num {
        font-size: 2.1rem !important;
        font-weight: 800 !important;
        color: #4f46e5 !important;
        margin-bottom: 4px !important;
    }
    .metric-label {
        font-size: 0.8rem !important;
        font-weight: 700 !important;
        color: #64748b !important;
        text-transform: uppercase !important;
        letter-spacing: 0.06em !important;
    }

    /* Badges */
    .badge {
        display: inline-block;
        padding: 4px 12px;
        border-radius: 9999px;
        font-size: 0.75rem;
        font-weight: 700;
        letter-spacing: 0.03em;
        text-transform: uppercase;
    }
    .badge-primary {
        background: #eef2ff !important;
        color: #4338ca !important;
        border: 1px solid #c7d2fe !important;
    }
    .badge-success {
        background: #ecfdf5 !important;
        color: #065f46 !important;
        border: 1px solid #a7f3d0 !important;
    }
    .badge-warning {
        background: #fffbeb !important;
        color: #92400e !important;
        border: 1px solid #fde68a !important;
    }

    /* =========================================================
       3. BUTTONS (PRIMARY & SECONDARY)
       ========================================================= */
    .stButton > button {
        background: linear-gradient(135deg, #4f46e5, #6366f1) !important;
        color: #ffffff !important;
        font-weight: 700 !important;
        border: none !important;
        border-radius: 12px !important;
        padding: 0.55rem 1.3rem !important;
        box-shadow: 0 4px 14px rgba(79, 70, 229, 0.25) !important;
        transition: all 0.15s ease !important;
    }
    .stButton > button:hover {
        transform: translateY(-1px) !important;
        box-shadow: 0 6px 18px rgba(79, 70, 229, 0.35) !important;
        filter: brightness(1.05) !important;
    }

    /* Secondary Buttons - High Contrast & Sharp */
    button[kind="secondary"] {
        background: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        color: #0f172a !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05) !important;
        font-weight: 600 !important;
    }
    button[kind="secondary"]:hover {
        background: #f1f5f9 !important;
        border-color: #4f46e5 !important;
        color: #4f46e5 !important;
    }
    button[kind="secondary"] * {
        color: #0f172a !important;
        font-weight: 600 !important;
    }

    /* =========================================================
       4. INPUTS, SELECTBOXES & DROPDOWNS (NO DARK BOXES!)
       ========================================================= */
    [data-testid="stTextInput"] input,
    [data-testid="stTextArea"] textarea {
        background-color: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 12px !important;
        color: #0f172a !important;
        font-weight: 500 !important;
    }
    [data-testid="stTextInput"] input:focus,
    [data-testid="stTextArea"] textarea:focus {
        border-color: #6366f1 !important;
        box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.15) !important;
    }

    /* Selectbox Light Styling */
    [data-testid="stSelectbox"] div[data-baseweb="select"] > div {
        background-color: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 12px !important;
        color: #0f172a !important;
    }
    [data-testid="stSelectbox"] div[data-baseweb="select"] * {
        color: #0f172a !important;
        font-weight: 600 !important;
    }
    div[data-baseweb="popover"] {
        background-color: #ffffff !important;
        border: 1px solid #e2e8f0 !important;
        border-radius: 12px !important;
    }
    div[data-baseweb="popover"] * {
        color: #0f172a !important;
    }

    label[data-testid="stWidgetLabel"] p {
        font-weight: 700 !important;
        color: #0f172a !important;
        font-size: 0.92rem !important;
    }

    /* =========================================================
       5. RADIO BUTTONS (FIX INVISIBLE LABELS!)
       ========================================================= */
    [data-testid="stRadio"] > label {
        color: #0f172a !important;
        font-weight: 700 !important;
        font-size: 0.95rem !important;
    }
    [data-testid="stRadio"] [data-testid="stMarkdownContainer"] p {
        color: #0f172a !important;
        font-weight: 600 !important;
        font-size: 0.92rem !important;
    }
    [data-testid="stRadio"] div[role="radiogroup"] label {
        background: #ffffff !important;
        border: 1px solid #e2e8f0 !important;
        padding: 6px 14px !important;
        border-radius: 10px !important;
        margin-right: 8px !important;
        transition: all 0.15s ease !important;
    }
    [data-testid="stRadio"] div[role="radiogroup"] label:hover {
        border-color: #cbd5e1 !important;
        background: #f8fafc !important;
    }

    /* =========================================================
       6. EXPANDERS (NO BLACK HEADERS!)
       ========================================================= */
    [data-testid="stExpander"] {
        background: #ffffff !important;
        border: 1px solid #e2e8f0 !important;
        border-radius: 14px !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.03) !important;
        margin-bottom: 12px !important;
        overflow: hidden !important;
    }
    [data-testid="stExpander"] details {
        background: #ffffff !important;
    }
    [data-testid="stExpander"] summary {
        background: #ffffff !important;
        border-radius: 14px !important;
        padding: 14px 18px !important;
    }
    [data-testid="stExpander"] summary:hover {
        background: #f8fafc !important;
    }
    [data-testid="stExpander"] summary * {
        color: #0f172a !important;
        font-weight: 700 !important;
        font-size: 0.95rem !important;
    }
    [data-testid="stExpander"] div[data-testid="stExpanderDetails"] {
        padding: 16px 18px !important;
        border-top: 1px solid #f1f5f9 !important;
    }

    /* =========================================================
       7. CHAT MESSAGES & CHAT INPUT (HIGH CONTRAST!)
       ========================================================= */
    [data-testid="stChatMessage"] {
        background: #ffffff !important;
        border: 1px solid #e2e8f0 !important;
        border-radius: 16px !important;
        box-shadow: 0 2px 8px rgba(0, 0, 0, 0.04) !important;
        margin-bottom: 14px !important;
        padding: 18px 20px !important;
    }
    [data-testid="stChatMessage"] * {
        color: #0f172a !important;
    }
    [data-testid="stChatMessage"] code {
        background: #f1f5f9 !important;
        color: #4f46e5 !important;
        padding: 2px 6px !important;
        border-radius: 6px !important;
    }
    [data-testid="stChatMessage"] pre {
        background: #f8fafc !important;
        border: 1px solid #e2e8f0 !important;
        border-radius: 10px !important;
    }

    /* Chat Input Light Bar */
    [data-testid="stChatInput"] {
        background-color: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 16px !important;
        box-shadow: 0 4px 15px rgba(0, 0, 0, 0.06) !important;
    }
    [data-testid="stChatInput"] textarea {
        background-color: transparent !important;
        color: #0f172a !important;
        font-weight: 500 !important;
    }
    [data-testid="stChatInput"] textarea::placeholder {
        color: #94a3b8 !important;
    }
    [data-testid="stChatInput"] button {
        color: #4f46e5 !important;
    }

    /* =========================================================
       8. SIDEBAR STYLING & NAVIGATION
       ========================================================= */
    [data-testid="stSidebar"] {
        background-color: #ffffff !important;
        border-right: 1px solid #e2e8f0 !important;
    }

    /* Sidebar Logo */
    [data-testid="stLogo"] {
        height: 48px !important;
        width: auto !important;
        margin-bottom: 0.75rem !important;
    }
    [data-testid="stLogo"] img {
        height: 44px !important;
        width: auto !important;
        object-fit: contain !important;
    }

    /* Nav links list */
    [data-testid="stSidebarNav"] div[data-testid="stSidebarNavSeparator"] {
        display: none !important;
    }

    [data-testid="stSidebarNav"] a {
        border-radius: 12px !important;
        margin: 3px 8px !important;
        padding: 9px 14px !important;
        transition: all 0.15s ease !important;
    }
    [data-testid="stSidebarNav"] a:hover {
        background-color: #f1f5f9 !important;
    }

    /* Active Navigation Item */
    [data-testid="stSidebarNav"] a[aria-current="page"] {
        background-color: #eef2ff !important;
        border: 1px solid #c7d2fe !important;
    }
    [data-testid="stSidebarNav"] a[aria-current="page"] span {
        color: #4338ca !important;
        font-weight: 700 !important;
    }
    [data-testid="stSidebarNav"] span {
        color: #334155 !important;
        font-weight: 600 !important;
        font-size: 0.92rem !important;
    }

    /* Progress bar */
    .stProgress > div > div > div > div {
        background: linear-gradient(90deg, #4f46e5, #06b6d4) !important;
        border-radius: 9999px !important;
    }

    /* Code editor box */
    .stTextArea textarea {
        font-family: 'JetBrains Mono', monospace !important;
        font-size: 0.9rem !important;
    }

    /* =========================================================
       9. MOBILE RESPONSIVENESS (<= 640px only — desktop untouched)
       ========================================================= */
    @media (max-width: 640px) {
        /* Tighter page gutters so content uses the full phone width. */
        .block-container {
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
        }

        /* Overflow safety: code blocks scroll internally, images shrink,
           and long unbroken strings wrap instead of pushing the page wide. */
        pre, [data-testid="stCodeBlock"] pre {
            overflow-x: auto !important;
            max-width: 100% !important;
        }
        img, video {
            max-width: 100% !important;
            height: auto !important;
        }
        [data-testid="stMarkdownContainer"] {
            overflow-wrap: break-word;
        }
        [data-testid="stDataFrame"],
        [data-testid="stTable"] {
            max-width: 100% !important;
        }

        /* Any column row with 4+ columns (KPI/metric strips) wraps into
           a readable ~2-per-row grid instead of squeezing. */
        [data-testid="stHorizontalBlock"]:has(> div:nth-child(4)) {
            flex-wrap: wrap !important;
            row-gap: 10px !important;
        }
        [data-testid="stHorizontalBlock"]:has(> div:nth-child(4)) > div {
            flex: 1 1 45% !important;
            min-width: 0 !important;
        }

        /* STACK markers: column rows that must become single-column.
           Marker divs are emitted immediately before st.columns() in
           views/*.py (same adjacency pattern as the exam palette). */
        [data-testid="stMarkdownContainer"]:has(#auth-layout-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#topbar-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#form-trio-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#topic-tutor-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#resource-row-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#teacher-qp-form-marker)
            + [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
            row-gap: 10px !important;
        }
        [data-testid="stMarkdownContainer"]:has(#auth-layout-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#topbar-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#form-trio-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#topic-tutor-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#resource-row-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#teacher-qp-form-marker)
            + [data-testid="stHorizontalBlock"] > div {
            flex: 1 1 100% !important;
            min-width: 0 !important;
        }

        /* WRAP markers: 3-column interactive rows -> ~2-per-row grid. */
        [data-testid="stMarkdownContainer"]:has(#quicklaunch-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#remedial-level-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#teacher-names-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#teacher-fac-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#exam-nav-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#teacher-exam-status-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#admin-actions-marker)
            + [data-testid="stHorizontalBlock"],
        [data-testid="stMarkdownContainer"]:has(#teacher-metrics3-marker)
            + [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
            row-gap: 8px !important;
        }
        [data-testid="stMarkdownContainer"]:has(#quicklaunch-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#remedial-level-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#teacher-names-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#teacher-fac-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#exam-nav-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#teacher-exam-status-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#admin-actions-marker)
            + [data-testid="stHorizontalBlock"] > div,
        [data-testid="stMarkdownContainer"]:has(#teacher-metrics3-marker)
            + [data-testid="stHorizontalBlock"] > div {
            flex: 1 1 45% !important;
            min-width: 0 !important;
        }

        /* Card-based column layouts (e.g. dashboard tracks + insights)
           stack into a single column instead of squeezing side-by-side. */
        [data-testid="stHorizontalBlock"]:has(.learnai-card) {
            flex-wrap: wrap !important;
            row-gap: 14px !important;
        }
        [data-testid="stHorizontalBlock"]:has(.learnai-card) > div {
            flex: 1 1 100% !important;
            min-width: 0 !important;
        }

        /* Metric card rows wrap into a 2-per-row grid. */
        [data-testid="stHorizontalBlock"]:has(.metric-box) {
            flex-wrap: wrap !important;
            row-gap: 10px !important;
        }
        [data-testid="stHorizontalBlock"]:has(.metric-box) > div {
            flex: 1 1 40% !important;
            min-width: 0 !important;
        }

        /* Final exam question palette: the 7-across button row wraps
           into a readable ~3-per-row grid. Marker is emitted by
           views/courses.py immediately before st.columns(7). */
        [data-testid="stMarkdownContainer"]:has(#exam-palette-marker)
            + [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
            row-gap: 8px !important;
        }
        [data-testid="stMarkdownContainer"]:has(#exam-palette-marker)
            + [data-testid="stHorizontalBlock"] > div {
            flex: 1 1 30% !important;
            min-width: 0 !important;
        }

        /* Diagnostic level picker: 4-across buttons -> 2x2 grid.
           Marker is emitted by views/assessments.py. */
        [data-testid="stMarkdownContainer"]:has(#diagnostic-level-marker)
            + [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
            row-gap: 8px !important;
        }
        [data-testid="stMarkdownContainer"]:has(#diagnostic-level-marker)
            + [data-testid="stHorizontalBlock"] > div {
            flex: 1 1 45% !important;
            min-width: 0 !important;
        }
    }
    </style>
    """, unsafe_allow_html=True)


def render_sidebar_header():
    """Renders sleek student profile snapshot and red sign out button docked at the bottom of the sidebar."""
    if st.session_state.get("logged_in") and st.session_state.get("user"):
        user = st.session_state["user"]
        with st.sidebar:
            st.markdown(f"""
            <div style="margin-top: 24px; padding-top: 16px; border-top: 1px solid #e2e8f0;">
                <div style="display: flex; align-items: center; gap: 12px; background: #f8fafc; padding: 12px 14px; border-radius: 14px; border: 1px solid #e2e8f0; margin-bottom: 12px;">
                    <div style="font-size: 26px;">{user.get('avatar', '🎓')}</div>
                    <div style="overflow: hidden;">
                        <div style="font-size: 14px; font-weight: 700; color: #0f172a; white-space: nowrap; text-overflow: ellipsis; overflow: hidden;">{user.get('name', 'Student')}</div>
                        <div style="font-size: 11px; color: #4f46e5; font-weight: 700;">{user.get('skill_level', 'Beginner')} • {user.get('xp_points', 100)} XP</div>
                    </div>
                </div>
            </div>
            """, unsafe_allow_html=True)

            if st.button("🚪 Sign Out", key="sidebar_logout_btn", use_container_width=True, type="secondary"):
                st.session_state.clear()
                st.session_state["_auth_bridge_clear"] = True
                st.rerun()
