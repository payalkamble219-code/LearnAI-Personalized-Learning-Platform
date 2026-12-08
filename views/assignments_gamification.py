import html
import sqlite3
import streamlit as st
import importlib
from utils.ui_theme import apply_custom_theme, render_sidebar_header
import database.data as db

# Dynamic reload to guarantee in-memory functions
if not hasattr(db, "get_assignments_with_submission_status"):
    importlib.reload(db)

get_assignments_with_submission_status = getattr(db, "get_assignments_with_submission_status", db.get_assignments_with_submission_status)
submit_student_assignment = getattr(db, "submit_student_assignment", db.submit_student_assignment)
get_platform_leaderboard = getattr(db, "get_platform_leaderboard", db.get_platform_leaderboard)
get_student_badges = getattr(db, "get_student_badges", db.get_student_badges)
get_student_by_id = getattr(db, "get_student_by_id", db.get_student_by_id)

apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to access assignments and the learner leaderboard.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

student_id = st.session_state["user"]["id"]
student = get_student_by_id(student_id) or st.session_state["user"]
st.session_state["user"] = student

# Deep links from the dashboard notification center
open_assignment_id = st.session_state.pop("open_assignment_id", None)
open_paper_id = st.session_state.pop("open_paper_id", None)
if open_assignment_id or open_paper_id:
    st.info(
        "🔔 Opening your notification — the related item is expanded below. "
        "Use the tabs to locate it if needed."
    )

# Header Hero
st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <div style="display: flex; align-items: center; gap: 14px;">
        <span style="font-size: 38px;">🏆</span>
        <div>
            <h2 style="margin: 0; color: #0f172a; font-weight: 800;">Assignments & Gamification Arena</h2>
            <p style="color: #475569; font-size: 0.95rem; margin: 4px 0 0 0;">
                Solve faculty coding challenges, earn platform effort points (XP), unlock prestige badges, and climb the leaderboard!
            </p>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# Gamification Level Progress Banner
xp = student.get("xp_points", 0)
if xp >= 1000:
    current_tier = "👑 LLM Grandmaster"
    next_tier = "Supreme AI Fellow (1500 XP)"
    tier_progress = min(1.0, (xp - 1000) / 500)
    level_color = "#7c3aed"
elif xp >= 500:
    current_tier = "🧠 Neural Architect"
    next_tier = "👑 LLM Grandmaster (1000 XP)"
    tier_progress = (xp - 500) / 500
    level_color = "#4f46e5"
elif xp >= 200:
    current_tier = "⚡ Algorithmic Explorer"
    next_tier = "🧠 Neural Architect (500 XP)"
    tier_progress = (xp - 200) / 300
    level_color = "#059669"
else:
    current_tier = "🌱 AI Apprentice"
    next_tier = "⚡ Algorithmic Explorer (200 XP)"
    tier_progress = xp / 200
    level_color = "#d97706"

st.markdown(f"""
<div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 18px 24px; margin: 12px 0 18px 0; box-shadow: 0 2px 6px rgba(0,0,0,0.03);">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 8px;">
        <div>
            <span style="color: #64748b; font-size: 0.8rem; font-weight: 700; text-transform: uppercase;">CURRENT TIER</span>
            <div style="font-size: 1.25rem; font-weight: 900; color: {level_color};">{current_tier}</div>
        </div>
        <div style="text-align: right;">
            <span style="color: #64748b; font-size: 0.8rem; font-weight: 700; text-transform: uppercase;">NEXT MILESTONE</span>
            <div style="font-size: 0.95rem; font-weight: 800; color: #0f172a;">{next_tier}</div>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)
st.progress(max(0.05, min(1.0, tier_progress)))

st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)

# -------------------------------------------------------------
# 3 INTERACTIVE TABS
# -------------------------------------------------------------
tab_tasks, tab_leader, tab_badges, tab_papers = st.tabs([
    "📝 Faculty Coding Assignments",
    "🏆 Global Learner Leaderboard",
    "🎖️ My Prestige Badges",
    "📄 Question Papers"
])

# -------------------------------------------------------------
# TAB 1: FACULTY ASSIGNMENTS
# -------------------------------------------------------------
with tab_tasks:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Active Faculty Assignments</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Submit code solutions to earn XP points directly credited towards your platform tier.</p>", unsafe_allow_html=True)

    student_assignments = get_assignments_with_submission_status(student_id)

    # Defensive dedupe: one card per assignment even if a join ever repeats a row
    _seen_ids = set()
    student_assignments = [
        a for a in student_assignments
        if not (a["id"] in _seen_ids or _seen_ids.add(a["id"]))
    ]

    if not student_assignments:
        st.info("No active assignments published by instructors at this time.")
    else:
        STATUS_LABELS = {
            "Pending Submission": "Pending Submission",
            "Submitted": "Submitted",
            "Under Review": "Under Review",
            "Graded": "Evaluated",
            "Evaluated": "Evaluated",
            "Resubmission Required": "Resubmission Required",
        }
        for a in student_assignments:
            raw_status = a["status"]
            status_label = STATUS_LABELS.get(raw_status, raw_status)
            is_submitted = raw_status in ("Submitted", "Graded", "Under Review", "Evaluated")
            status_color = "#059669" if raw_status in ("Graded", "Evaluated") else ("#4f46e5" if raw_status in ("Submitted", "Under Review") else "#d97706")
            score_label = f"• Score: {a['score_xp']} XP" if raw_status in ("Graded", "Evaluated") else ""

            with st.expander(f"{'✅' if is_submitted else '📝'} {a['title']} — Due {a['due_date']} (Reward: +{a['max_xp']} XP)", expanded=(not is_submitted) or a["id"] == open_assignment_id):
                st.markdown(
                    f"**Curriculum:** {html.escape(str(a['course_title']))}"
                    + (f" • **Subject:** {html.escape(str(a['subject_course']))}" if a.get('subject_course') else "")
                    + (f" • **Topic:** {html.escape(str(a['topic_title']))}" if a.get('topic_title') else "")
                    + (f" • **Chapter:** {html.escape(str(a['chapter_topic']))}" if a.get('chapter_topic') else "")
                    + f" • **Instructor:** {html.escape(str(a['teacher_name']))}\n\n"
                    + f"> {html.escape(str(a['description']))}\n\n"
                    + f"**Status:** {html.escape(status_label)} {html.escape(str(score_label))}"
                    + f" • **Language:** {html.escape(str(a.get('programming_language') or 'Python'))}"
                    + f" • **Max Marks:** {a.get('max_marks') or 100}"
                )

                detail_sections = [
                    ("🧩 Problem Statement", a.get("problem_statement")),
                    ("📋 Detailed Instructions", a.get("detailed_instructions")),
                    ("✅ Requirements", a.get("requirements")),
                    ("🗂️ Input Dataset", a.get("input_dataset")),
                    ("🎯 Expected Output", a.get("expected_output")),
                ]
                for label, value in detail_sections:
                    if value:
                        st.markdown(f"**{label}**")
                        st.markdown(f"> {html.escape(str(value))}")

                if a["teacher_feedback"]:
                    st.markdown(
                        f"**👨‍🏫 Instructor Evaluation & Feedback:**\n\n"
                        f"> {html.escape(str(a['teacher_feedback']))}"
                    )

                resubmit_mode = st.session_state.get(f"resubmit_mode_{a['id']}", False)
                has_submission = is_submitted or raw_status == "Resubmission Required"

                if raw_status in ("Graded", "Evaluated"):
                    st.markdown(
                        "<div style='background:#ecfdf5;border:1px solid #a7f3d0;"
                        "border-radius:10px;padding:12px 16px;margin-top:8px;'>"
                        "<b style='color:#047857;'>🔒 Submission locked</b>"
                        "<span style='color:#475569;font-size:0.85rem;'> — this assignment has already been graded and can no longer be resubmitted.</span>"
                        "</div>",
                        unsafe_allow_html=True,
                    )
                elif has_submission and not resubmit_mode:
                    # Read-only submitted state
                    pending_review = raw_status in ("Submitted", "Under Review", "Resubmission Required")
                    st.markdown(
                        "<div style='background:#f8fafc;border:1px solid #e2e8f0;"
                        "border-radius:10px;padding:12px 16px;margin-top:8px;'>"
                        f"<b style='color:#1d4ed8;'>📨 {html.escape(status_label)}</b>"
                        + (f"<span style='color:#94a3b8;font-size:0.85rem;'> • submitted {html.escape(str(a.get('submitted_at') or '')[:16])}</span>" if a.get('submitted_at') else "")
                        + ("<div style='margin-top:6px;'><span class='badge badge-warning'>⏳ Pending Review</span></div>" if pending_review else "")
                        + "</div>",
                        unsafe_allow_html=True,
                    )
                    if a["submission_text"]:
                        st.markdown("**Your submitted solution (read-only):**")
                        st.code(a["submission_text"], language="python")
                    rc1, rc2 = st.columns([1, 4])
                    with rc1:
                        if st.button("🔄 Resubmit", key=f"resubmit_btn_{a['id']}",
                                     use_container_width=True):
                            st.session_state[f"resubmit_mode_{a['id']}"] = True
                            st.rerun()
                else:
                    with st.form(f"submit_form_{a['id']}"):
                        default_code = a["submission_text"] if a["submission_text"] else a["starter_code"]
                        user_sol = st.text_area(
                            "Your Python Code Solution:",
                            value=default_code,
                            height=140,
                            placeholder="Write or paste your working Python code here..."
                        )
                        uploaded_file = st.file_uploader(
                            "Or upload a solution file (.py / .ipynb / .txt)",
                            type=["py", "ipynb", "txt"],
                            key=f"upload_{a['id']}",
                        )
                        is_resubmit = has_submission
                        sub_btn = st.form_submit_button(
                            "🔄 Resubmit Solution" if is_resubmit else "📤 Submit Solution & Earn +25 XP",
                            use_container_width=True,
                            type="primary"
                        )

                        if sub_btn:
                            file_text = ""
                            if uploaded_file is not None:
                                try:
                                    file_text = uploaded_file.getvalue().decode("utf-8", errors="replace")
                                except Exception:
                                    file_text = ""
                            combined = user_sol.strip()
                            if file_text.strip():
                                header = f"# Uploaded file: {uploaded_file.name}\n"
                                combined = (header + file_text.strip() +
                                            ("\n\n# --- Pasted code ---\n" + combined if combined else "")).strip()
                            if not combined:
                                st.error("Please write code or upload a solution file before submitting.")
                            else:
                                try:
                                    submit_student_assignment(a["id"], student_id, combined)
                                except (PermissionError, ValueError, sqlite3.Error) as error:
                                    st.error(str(error))
                                else:
                                    st.session_state.pop(f"resubmit_mode_{a['id']}", None)
                                    st.success(
                                        "🎉 Assignment submitted! XP is credited once per assignment. "
                                        "Your instructor will review and award any additional XP."
                                    )
                                    st.rerun()

# -------------------------------------------------------------
# TAB 2: GLOBAL LEADERBOARD
# -------------------------------------------------------------
with tab_leader:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Global Learner Rankings</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Competitive ranking updated in real-time based on total XP points, daily streaks, and quiz performance.</p>", unsafe_allow_html=True)

    leaderboard = get_platform_leaderboard(limit=15)

    for item in leaderboard:
        is_me = item["id"] == student_id
        border_color = "#4f46e5" if is_me else "#e2e8f0"
        rank_bg = "#fef3c7" if item["rank"] == 1 else ("#f1f5f9" if item["rank"] == 2 else ("#fff7ed" if item["rank"] == 3 else "#ffffff"))

        border_val = "2px solid #4f46e5" if is_me else "1px solid #e2e8f0"
        you_tag = '<span style="background: #4f46e5; color: white; padding: 2px 8px; border-radius: 10px; font-size: 0.72rem; font-weight: 700;">YOU</span>' if is_me else ''

        st.markdown(f"""
        <div style="background: {rank_bg}; border: {border_val}; border-radius: 14px; padding: 14px 20px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; box-shadow: 0 1px 4px rgba(0,0,0,0.02);">
            <div style="display: flex; align-items: center; gap: 14px;">
                <span style="font-weight: 900; font-size: 1.15rem; color: #0f172a; min-width: 90px;">{item['rank_label']}</span>
                <span style="font-size: 26px;">{item.get('avatar', '🎓')}</span>
                <div>
                    <b style="color: #0f172a; font-size: 1rem;">{item['name']} {you_tag}</b>
                    <span style="color: #4f46e5; font-size: 0.8rem; font-weight: 700; margin-left: 8px;">{item['tier']}</span>
                    <div style="color: #64748b; font-size: 0.8rem;">{item.get('goal', 'AI Practitioner')}</div>
                </div>
            </div>
            <div style="display: flex; gap: 16px; align-items: center;">
                <div style="text-align: center;">
                    <div style="font-weight: 800; color: #d97706; font-size: 0.95rem;">🔥 {item['streak_days']}d</div>
                    <div style="font-size: 0.68rem; color: #64748b; font-weight: 700;">STREAK</div>
                </div>
                <div style="text-align: center;">
                    <div style="font-weight: 800; color: #059669; font-size: 0.95rem;">{item['avg_quiz']}%</div>
                    <div style="font-size: 0.68rem; color: #64748b; font-weight: 700;">ACCURACY</div>
                </div>
                <div style="text-align: center; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 4px 14px;">
                    <div style="font-weight: 900; color: #4f46e5; font-size: 1.15rem;">⚡ {item['xp_points']}</div>
                    <div style="font-size: 0.68rem; color: #64748b; font-weight: 700;">XP POINTS</div>
                </div>
            </div>
        </div>
        """, unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB 3: PRESTIGE BADGES
# -------------------------------------------------------------
with tab_badges:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Your Unlocked Achievement Badges</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Milestones are unlocked through lesson progress, quiz mastery, and study streaks.</p>", unsafe_allow_html=True)

    badges = get_student_badges(student_id)

    if not badges:
        st.info("No badges earned yet. Complete your first lesson or quiz to start unlocking badges!")
    else:
        b_cols = st.columns(2)
        for idx, b in enumerate(badges):
            col = b_cols[idx % 2]
            with col:
                st.markdown(f"""
                <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 16px; margin-bottom: 12px; display: flex; align-items: center; gap: 14px; box-shadow: 0 1px 4px rgba(0,0,0,0.02);">
                    <div style="font-size: 36px; background: #f8fafc; border-radius: 50%; width: 56px; height: 56px; display: flex; align-items: center; justify-content: center; border: 1px solid #e2e8f0;">
                        {b['badge_icon']}
                    </div>
                    <div>
                        <div style="font-weight: 800; color: #0f172a; font-size: 0.95rem;">{b['badge_name']}</div>
                        <div style="color: #64748b; font-size: 0.82rem; margin: 2px 0 4px 0;">{b['badge_desc']}</div>
                        <span style="background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; padding: 2px 8px; border-radius: 8px; font-size: 0.72rem; font-weight: 700;">
                            Unlocked {b.get('earned_at', '')[:10]}
                        </span>
                    </div>
                </div>
                """, unsafe_allow_html=True)

# -------------------------------------------------------------
# TAB 4: PUBLISHED QUESTION PAPERS (approved by teachers only)
# -------------------------------------------------------------
with tab_papers:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 10px;'>Published Question Papers</h4>", unsafe_allow_html=True)
    st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Question papers approved by your instructors for courses you are enrolled in. These are practice papers — they do not affect quiz scores or XP.</p>", unsafe_allow_html=True)

    try:
        student_papers = db.get_student_paper_submissions(student_id)
    except sqlite3.Error as err:
        st.error(f"Could not load question papers: {err}")
        student_papers = []

    if not student_papers:
        st.info("No published question papers for your enrolled courses yet.")
    else:
        for paper in student_papers:
            with st.expander(
                f"📄 {paper['course_title']} — {paper['topic_label']} "
                f"({paper['difficulty']}, {paper['total_marks']} marks, "
                f"{paper['question_count']} questions)",
                expanded=paper["id"] == open_paper_id,
            ):
                for i, q in enumerate(paper.get("questions", []), 1):
                    st.markdown(f"**Q{i}.** [{q['qtype'].upper()} — {q['marks']}m] {html.escape(q['prompt'])}")
                    if q.get("options"):
                        for opt in q["options"]:
                            st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{html.escape(str(opt))}")
                    st.markdown("<div style='height: 4px;'></div>", unsafe_allow_html=True)
                st.download_button(
                    "⬇️ Download as text",
                    data=db.render_paper_text(paper),
                    file_name=f"question_paper_{paper['id']}.txt",
                    mime="text/plain",
                    key=f"qp_dl_{paper['id']}",
                )

                # --- Answer submission / evaluation status ---
                submission = paper.get("submission")
                answer_map = paper.get("answers", {})
                questions = paper.get("questions", [])

                if submission and submission["status"] == "checked":
                    pct = submission.get("percentage")
                    result = submission.get("result")
                    result_color = "#059669" if result == "PASS" else "#dc2626"
                    result_bg = "#ecfdf5" if result == "PASS" else "#fef2f2"
                    result_border = "#a7f3d0" if result == "PASS" else "#fecaca"
                    st.markdown(
                        f"<div style='background:{result_bg};border:1px solid {result_border};"
                        f"border-radius:12px;padding:16px 20px;margin-top:10px;'>"
                        f"<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;'>"
                        f"<div>"
                        f"<div style='font-size:1.05rem;font-weight:800;color:#0f172a;'>"
                        f"Obtained Marks: {submission['total_awarded']}/{submission['total_max']}</div>"
                        f"<div style='color:#475569;font-size:0.9rem;'>"
                        f"Percentage: <b>{pct}%</b> &nbsp;•&nbsp; Result: "
                        f"<b style='color:{result_color};'>{result or '—'}</b> "
                        f"<span style='color:#64748b;'>(PASS ≥ 40%)</span></div>"
                        f"</div></div></div>",
                        unsafe_allow_html=True,
                    )
                    if submission.get("feedback"):
                        st.info(f"Teacher feedback: {submission['feedback']}")
                    for i, q in enumerate(questions, 1):
                        ans = answer_map.get(q["id"], {})
                        awarded = ans.get("awarded_marks")
                        note = ans.get("teacher_note")
                        marks_txt = f" — {awarded}/{q['marks']}m" if awarded is not None else ""
                        st.markdown(
                            f"**Q{i}.** {html.escape(q['prompt'][:120])}{marks_txt}"
                        )
                        if ans.get("student_answer"):
                            st.text_area(
                                "Your submitted answer",
                                value=str(ans["student_answer"]),
                                height=110,
                                disabled=True,
                                key=f"ppa_checked_{paper['id']}_{q['id']}",
                            )
                        if note:
                            st.caption(f"Teacher note: {html.escape(str(note))}")
                elif submission and submission["status"] == "submitted":
                    st.markdown(
                        "<div style='background:#eff6ff;border:1px solid #bfdbfe;"
                        "border-radius:10px;padding:12px 16px;margin-top:10px;'>"
                        "<b style='color:#1e40af;'>📨 Submitted Successfully</b>"
                        "<span style='color:#475569;font-size:0.85rem;'> — awaiting teacher evaluation. This submission is locked.</span>"
                        "</div>",
                        unsafe_allow_html=True,
                    )
                    for i, q in enumerate(questions, 1):
                        ans = answer_map.get(q["id"], {})
                        st.markdown(f"**Q{i}.** {html.escape(q['prompt'][:120])}")
                        if ans.get("student_answer"):
                            st.text_area(
                                "Your submitted answer",
                                value=str(ans["student_answer"]),
                                height=70,
                                disabled=True,
                                key=f"ppr_{paper['id']}_{q['id']}",
                            )
                        else:
                            st.caption("(no answer submitted)")
                else:
                    st.caption("✍️ Write your answers below and submit when ready.")
                    with st.form(f"paper_answers_{paper['id']}", clear_on_submit=False):
                        answer_inputs = {}
                        for i, q in enumerate(questions, 1):
                            answer_inputs[q["id"]] = st.text_area(
                                f"Q{i}. {q['prompt'][:100]}",
                                value="",
                                height=70,
                                key=f"ppa_{paper['id']}_{q['id']}",
                            )
                        submitted_paper = st.form_submit_button(
                            "📤 Submit answers",
                            type="primary",
                        )
                        if submitted_paper:
                            try:
                                db.submit_paper_answers(
                                    student_id=student_id,
                                    paper_id=paper["id"],
                                    answers=answer_inputs,
                                )
                                st.success("Answers submitted successfully.")
                                st.rerun()
                            except (ValueError, PermissionError, sqlite3.Error) as err:
                                st.error(str(err))
