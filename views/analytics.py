import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
import pandas as pd
from utils import learning_insights
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from database.data import (
    get_student_enrollments,
    get_student_assessments,
    get_student_recommendations,
    get_student_topic_analytics,
    get_student_topic_quiz_history,
)

apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to view analytics.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

student = st.session_state["user"]
student_id = student["id"]

enrollments = get_student_enrollments(student_id)
assessments = get_student_assessments(student_id)
recommendations = get_student_recommendations(student_id)
topic_analytics = get_student_topic_analytics(student_id)
topic_quiz_history = get_student_topic_quiz_history(student_id)

st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <h2 style="margin: 0; color: #0f172a; font-weight: 800;">📈 Learning Analytics & AI Recommendations</h2>
    <p style="color: #475569; font-size: 0.95rem; margin-top: 6px; margin-bottom: 0;">
        Track your knowledge velocity, review assessment history, and act on personalized AI curriculum interventions.
    </p>
</div>
""", unsafe_allow_html=True)

# Top charts row
col_chart1, col_chart2 = st.columns(2)

with col_chart1:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700;'>🎯 Track Completion Progress</h4>", unsafe_allow_html=True)
    if enrollments:
        df_enr = pd.DataFrame([
            {"Track": e["title"].split(":")[0][:24], "Progress": e["progress_pct"]}
            for e in enrollments
        ])
        fig_enr = px.bar(
            df_enr,
            x="Progress",
            y="Track",
            orientation="h",
            color="Progress",
            color_continuous_scale=["#6366f1", "#0284c7", "#059669"],
            range_x=[0, 100],
            text="Progress"
        )
        fig_enr.update_layout(
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(248, 250, 252, 0.8)",
            font=dict(color="#1e293b", family="Plus Jakarta Sans", size=12),
            height=300,
            margin=dict(l=10, r=10, t=10, b=10),
            coloraxis_showscale=False,
            xaxis=dict(gridcolor="#e2e8f0"),
            yaxis=dict(gridcolor="#e2e8f0")
        )
        fig_enr.update_traces(texttemplate='%{text}%', textposition='outside')
        st.plotly_chart(fig_enr, use_container_width=True)
    else:
        st.info("No enrolled tracks found. Enroll in a course to view completion charts.")

with col_chart2:
    st.markdown("<h4 style='color: #0f172a; font-weight: 700;'>🧠 Assessment Score Trends</h4>", unsafe_allow_html=True)
    if assessments:
        df_ass = pd.DataFrame(assessments)
        fig_ass = px.line(
            df_ass,
            x="taken_at",
            y="percentage",
            markers=True,
            labels={"percentage": "Score (%)", "taken_at": "Date Taken"}
        )
        fig_ass.update_traces(line_color="#4f46e5", line_width=3, marker=dict(size=10, color="#7c3aed"))
        fig_ass.update_layout(
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(248, 250, 252, 0.8)",
            font=dict(color="#1e293b", family="Plus Jakarta Sans", size=12),
            height=300,
            margin=dict(l=10, r=10, t=10, b=10),
            yaxis_range=[0, 105],
            xaxis=dict(gridcolor="#e2e8f0"),
            yaxis=dict(gridcolor="#e2e8f0")
        )
        st.plotly_chart(fig_ass, use_container_width=True)
    else:
        st.info("No quiz data yet. Take an AI diagnostic assessment to unlock performance trends!")

st.markdown("<div style='height: 20px;'></div>", unsafe_allow_html=True)

# Recommendations Section
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>🤖 Targeted AI Curriculum Interventions</h3>", unsafe_allow_html=True)

if recommendations:
    for rec in recommendations:
        priority_class = "badge-warning" if rec["priority"] == "High" else "badge-primary"
        st.markdown(f"""
        <div class="learnai-card" style="border-left: 4px solid #4f46e5;">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                <span class="badge {priority_class}">{rec['priority']} Priority</span>
                <span style="font-size: 0.82rem; color: #64748b; font-weight: 600;">Domain: {rec['category']} • {rec['created_at'][:10]}</span>
            </div>
            <h4 style="color: #0f172a; margin: 4px 0 6px 0; font-weight: 700;">{rec['title']}</h4>
            <p style="color: #475569; font-size: 0.92rem; line-height: 1.5; margin-bottom: 0;">
                {rec['reason']}
            </p>
        </div>
        """, unsafe_allow_html=True)
else:
    st.info("Complete an assessment to generate your customized AI recommendations.")

st.markdown("<div style='height: 20px;'></div>", unsafe_allow_html=True)

# Assessment History Table
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>📜 Assessment Diagnostic Log</h3>", unsafe_allow_html=True)
if assessments:
    df_history = pd.DataFrame(assessments)[["topic", "score", "total", "percentage", "weak_areas", "taken_at"]]
    df_history.columns = ["Topic", "Score", "Total", "Percentage (%)", "Areas for Growth", "Timestamp"]
    st.dataframe(df_history, use_container_width=True)
else:
    st.write("No assessment records found.")

st.markdown("<div style='height: 20px;'></div>", unsafe_allow_html=True)
st.markdown("### Chapter and topic progress")
if topic_analytics:
    st.dataframe([{
        "Course": item["course_title"],
        "Chapter": item["chapter_title"],
        "Topic": item["topic_title"],
        "Status": "Completed" if item["completed"] else "Pending",
        "Latest topic quiz": (
            f"{item['latest_percentage']}%"
            if item["latest_percentage"] is not None else "Not attempted"
        ),
        "Needs revision": item["weak_topic"],
    } for item in topic_analytics], use_container_width=True)
    weak_topics = [item for item in topic_analytics if item["weak_topic"]]
    if weak_topics:
        st.markdown("#### Suggested revision")
        for item in weak_topics:
            st.info(
                f"Review **{item['topic_title']}** in {item['course_title']} "
                f"(latest quiz: {item['latest_percentage']}%)."
            )
else:
    st.info("Topic analytics appear after you enroll in a course with chapter/topic content.")

st.markdown("### Topic quiz history")
if topic_quiz_history:
    st.dataframe([{
        "Course": item["course_title"],
        "Chapter": item["chapter_title"],
        "Topic": item["topic_title"],
        "Quiz": item["quiz_title"],
        "Score": f"{item['score']}/{item['total_marks']}",
        "Percentage": f"{item['percentage']}%",
        "Result": "Passed" if item["passed"] else "Review needed",
        "Attempted": item["attempted_at"],
    } for item in topic_quiz_history], use_container_width=True)
else:
    st.info("No topic quiz attempts have been recorded.")

# -------------------------------------------------------------
# AI SMART LEARNING PATH (derived from verified student data only)
# -------------------------------------------------------------
st.markdown("<div style='height: 20px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>🗺️ AI Smart Learning Path</h3>", unsafe_allow_html=True)
st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>A personalized roadmap built from your actual assessment answers, enrollments and topic progress. Weak areas are only flagged when supported by multiple missed questions — never a single answer.</p>", unsafe_allow_html=True)

learning_path = learning_insights.build_learning_path(student_id, use_gemini=False)

if learning_path["insufficient_data"]:
    st.info(learning_path["insufficient_reason"])
else:
    if st.button("✨ Generate AI Path Explanation", key="lp_gemini_btn"):
        with st.spinner("Asking Gemini for a summary..."):
            st.session_state["lp_gemini_summary"] = {
                "student_id": student_id,
                "text": learning_insights.build_learning_path(
                    student_id, use_gemini=True
                )["gemini_summary"],
            }
        st.rerun()
    lp_cache = st.session_state.get("lp_gemini_summary")
    gemini_path_text = lp_cache["text"] if lp_cache and lp_cache.get("student_id") == student_id else None
    if gemini_path_text:
        st.markdown(f"""
        <div class="learnai-card" style="border-left: 4px solid #7c3aed;">
            <span class="badge badge-primary">Gemini Explanation</span>
            <p style="color: #475569; font-size: 0.92rem; margin: 6px 0 0 0;">{gemini_path_text}</p>
        </div>
        """, unsafe_allow_html=True)

    if learning_path["next_step"]:
        ns = learning_path["next_step"]
        st.markdown(f"""
        <div class="learnai-card" style="border-left: 4px solid #059669;">
            <span class="badge badge-primary">Study Next</span>
            <h4 style="color: #0f172a; margin: 6px 0 4px 0; font-weight: 700;">{ns['text']}</h4>
            <p style="color: #64748b; font-size: 0.82rem; margin: 0;">Basis: {ns['evidence']} • from your recorded activity</p>
        </div>
        """, unsafe_allow_html=True)

    if learning_path["weak_concepts"]:
        st.markdown("<b style='color: #0f172a;'>Concepts needing revision (verified from your answers)</b>", unsafe_allow_html=True)
        for w in learning_path["weak_concepts"][:5]:
            st.markdown(f"""
            <div class="learnai-card">
                <div style="display:flex; justify-content:space-between;">
                    <b style="color:#0f172a;">{w['concept']}</b>
                    <span class="badge badge-warning">{w['accuracy']}% accuracy</span>
                </div>
                <p style="color:#475569; font-size:0.85rem; margin:4px 0 0 0;">
                    Missed {w['missed']} of {w['seen']} questions across {w['attempts']} attempt(s).
                </p>
            </div>
            """, unsafe_allow_html=True)

    if learning_path["roadmap"]:
        st.markdown("<b style='color: #0f172a;'>Suggested roadmap</b>", unsafe_allow_html=True)
        for i, step in enumerate(learning_path["roadmap"], 1):
            st.markdown(f"""
            <div class="learnai-card" style="padding: 10px 16px;">
                <b style="color:#4f46e5;">{i}.</b> <b style="color:#0f172a;">{step['step']}</b><br/>
                <span style="color:#475569; font-size:0.85rem;">{step['detail']} <i>({step['evidence']})</i></span>
            </div>
            """, unsafe_allow_html=True)

    uncertain = {t: m for t, m in learning_path["track_matches"].items() if m["certainty"] != "matched"}
    if uncertain:
        st.caption("Note: some diagnostic tracks could not be confidently matched to your enrolled courses, so a course-specific recommendation is withheld for them.")

# -------------------------------------------------------------
# AI KNOWLEDGE GAP DETECTION (per-question answer analysis)
# -------------------------------------------------------------
st.markdown("<div style='height: 20px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>🔍 Knowledge Gap Detection</h3>", unsafe_allow_html=True)
st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Analyzes the questions you actually answered — not just scores — to find recurring concept gaps with evidence.</p>", unsafe_allow_html=True)

gap_report = learning_insights.detect_knowledge_gaps(student_id, use_gemini=False)

if gap_report["insufficient_data"]:
    st.info(gap_report["insufficient_reason"])
else:
    if st.button("✨ Generate AI Gap Explanation", key="gap_gemini_btn"):
        with st.spinner("Asking Gemini for a summary..."):
            st.session_state["gap_gemini_summary"] = {
                "student_id": student_id,
                "text": learning_insights.detect_knowledge_gaps(
                    student_id, use_gemini=True
                )["gemini_summary"],
            }
        st.rerun()
    gap_cache = st.session_state.get("gap_gemini_summary")
    gemini_gap_text = gap_cache["text"] if gap_cache and gap_cache.get("student_id") == student_id else None
    if gemini_gap_text:
        st.markdown(f"""
        <div class="learnai-card" style="border-left: 4px solid #7c3aed;">
            <span class="badge badge-primary">Gemini Explanation</span>
            <p style="color: #475569; font-size: 0.92rem; margin: 6px 0 0 0;">{gemini_gap_text}</p>
        </div>
        """, unsafe_allow_html=True)

    if gap_report["gaps"]:
        st.markdown("<b style='color: #0f172a;'>Confirmed knowledge gaps</b>", unsafe_allow_html=True)
        for g in gap_report["gaps"][:6]:
            st.markdown(f"""
            <div class="learnai-card" style="border-left: 4px solid #dc2626;">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                    <b style="color:#0f172a;">{g['concept']}</b>
                    <span class="badge badge-warning">{g['accuracy_pct']}% accuracy</span>
                </div>
                <p style="color:#475569; font-size:0.85rem; margin:4px 0 0 0;">
                    {g['evidence']} — flagged only after repeated misses.
                </p>
            </div>
            """, unsafe_allow_html=True)
            for s in g["samples"][:1]:
                st.caption(f"Example missed question ({s['assessment_topic']}): {s['question']}")
                st.caption(f"Correct answer: {s['correct_answer']} — {s['explanation']}")
    else:
        st.success("No concept met the evidence threshold for a confirmed gap. Keep practicing!")

    if gap_report["watchlist"]:
        st.markdown("<b style='color: #0f172a;'>Watchlist (single misses — not enough evidence to confirm)</b>", unsafe_allow_html=True)
        st.write(", ".join(
            f"{w['concept']} ({w['evidence']})" for w in gap_report["watchlist"][:8]
        ))

    if gap_report["track_summary"]:
        st.markdown("<b style='color: #0f172a;'>Verified track performance</b>", unsafe_allow_html=True)
        st.dataframe([{
            "Diagnostic Track": t["track"],
            "Attempts": t["attempts"],
            "Avg Score": f"{t['avg_score_pct']}%",
        } for t in gap_report["track_summary"]], use_container_width=True, hide_index=True)

# -------------------------------------------------------------
# COURSE QUIZ WEAKNESS (per-answer analysis of topic quizzes)
# -------------------------------------------------------------
st.markdown("<div style='height: 20px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>🧩 Course Quiz Weakness</h3>", unsafe_allow_html=True)
st.markdown("<p style='color: #64748b; font-size: 0.9rem;'>Analyzes your actual topic quiz answers — which questions you got wrong and why — to find topics that need revision. A topic is only flagged after repeated misses.</p>", unsafe_allow_html=True)

quiz_weakness = learning_insights.detect_course_quiz_weakness(student_id, use_gemini=False)

if quiz_weakness["insufficient_data"]:
    st.info(quiz_weakness["insufficient_reason"])
else:
    if st.button("✨ Generate AI Quiz Weakness Explanation", key="cq_gemini_btn"):
        with st.spinner("Asking Gemini for a summary..."):
            st.session_state["cq_gemini_summary"] = {
                "student_id": student_id,
                "text": learning_insights.detect_course_quiz_weakness(
                    student_id, use_gemini=True
                )["gemini_summary"],
            }
        st.rerun()
    cq_cache = st.session_state.get("cq_gemini_summary")
    gemini_cq_text = cq_cache["text"] if cq_cache and cq_cache.get("student_id") == student_id else None
    if gemini_cq_text:
        st.markdown(f"""
        <div class="learnai-card" style="border-left: 4px solid #7c3aed;">
            <span class="badge badge-primary">Gemini Explanation</span>
            <p style="color: #475569; font-size: 0.92rem; margin: 6px 0 0 0;">{gemini_cq_text}</p>
        </div>
        """, unsafe_allow_html=True)

    if quiz_weakness["gaps"]:
        st.markdown("<b style='color: #0f172a;'>Topics needing revision (verified from your answers)</b>", unsafe_allow_html=True)
        for g in quiz_weakness["gaps"][:6]:
            st.markdown(f"""
            <div class="learnai-card" style="border-left: 4px solid #dc2626;">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                    <b style="color:#0f172a;">{g['topic']}</b>
                    <span class="badge badge-warning">{g['accuracy_pct']}% accuracy</span>
                </div>
                <p style="color:#475569; font-size:0.85rem; margin:4px 0 0 0;">
                    {g['evidence']} — flagged only after repeated misses.
                </p>
            </div>
            """, unsafe_allow_html=True)
            for s in g["samples"][:1]:
                st.caption(f"Example missed question ({s['course_title']} • {s['topic_title']}): {s['question']}")
                st.caption(f"Your answer: {s['selected_answer']} • Correct: {s['correct_answer']} — {s['explanation']}")
    else:
        st.success("No topic met the evidence threshold for confirmed weakness. Keep practicing!")

    if quiz_weakness["watchlist"]:
        st.markdown("<b style='color: #0f172a;'>Watchlist (single misses — not enough evidence to confirm)</b>", unsafe_allow_html=True)
        st.write(", ".join(
            f"{w['topic']} ({w['evidence']})" for w in quiz_weakness["watchlist"][:8]
        ))

    if quiz_weakness["topic_summary"]:
        st.markdown("<b style='color: #0f172a;'>Verified topic quiz performance</b>", unsafe_allow_html=True)
        st.dataframe([{
            "Topic": t["topic"],
            "Attempts": t["attempts"],
            "Questions Seen": t["questions_seen"],
            "Questions Missed": t["questions_missed"],
            "Accuracy": f"{t['accuracy_pct']}%",
        } for t in quiz_weakness["topic_summary"]], use_container_width=True, hide_index=True)
