import random
import sqlite3
import uuid

import streamlit as st
from streamlit.errors import StreamlitAPIException

import database.data as db
from database.quiz_content import LEVELS, QUIZ_BANK
from utils.email_otp import send_quiz_progress_email
from utils.parent_notifications import send_to_linked_parents
from utils.ui_theme import apply_custom_theme, render_sidebar_header


apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to enter the Diagnostic Assessment Arena.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

student_id = st.session_state["user"]["id"]
student = db.get_student_by_id(student_id) or st.session_state["user"]
st.session_state["user"] = student

# Hero Container
st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 14px;">
        <div>
            <h2 style="margin: 0; color: #0f172a; font-weight: 800;">🧠 Smart AI Diagnostic Assessment Arena</h2>
            <p style="color: #475569; font-size: 0.95rem; margin-top: 6px; margin-bottom: 0;">
                Gamified evaluations that test technical depth, award streak multipliers, diagnose knowledge gaps, and power your personalized curriculum.
            </p>
        </div>
        <div>
            <span style="background: #eef2ff; color: #4f46e5; border: 1px solid #c7d2fe; padding: 6px 14px; border-radius: 20px; font-weight: 700; font-size: 0.85rem;">
                🎮 GAMIFIED MODE ACTIVE
            </span>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

# 4 Stat HUD Cards
streak_val = student.get("streak_days", 1)
multiplier = 1.5 if streak_val >= 3 else 1.0

h1, h2, h3, h4 = st.columns(4)

with h1:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #d97706;">🔥 {streak_val}d</div>
        <div class="metric-label">Active Study Streak</div>
    </div>
    """, unsafe_allow_html=True)

with h2:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #4f46e5;">{multiplier}x</div>
        <div class="metric-label">XP Multiplier Active</div>
    </div>
    """, unsafe_allow_html=True)

with h3:
    st.markdown(f"""
    <div class="metric-box">
        <div class="metric-num" style="color: #059669;">⚡ {student.get('xp_points', 100)}</div>
        <div class="metric-label">Current Total XP</div>
    </div>
    """, unsafe_allow_html=True)

with h4:
    st.markdown("""
    <div class="metric-box">
        <div class="metric-num" style="color: #7c3aed;">🏆 S-Tier</div>
        <div class="metric-label">Target Mastery Rank</div>
    </div>
    """, unsafe_allow_html=True)

st.markdown("<div style='height: 18px;'></div>", unsafe_allow_html=True)

# Track selection
col_sel1, col_sel2 = st.columns([2, 1])
with col_sel1:
    topic_choice = st.selectbox("Select Arena Challenge Track:", list(QUIZ_BANK.keys()))
with col_sel2:
    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
    st.markdown(
        "<span style='color: #059669; font-weight: 700; font-size: 0.9rem;'>"
        "🎯 Potential Bounty: <b>+150 XP</b></span>",
        unsafe_allow_html=True,
    )

progress = db.get_quiz_progress(student_id, topic_choice)
unlocked_level = progress["unlocked_level"]
level_state_key = f"diagnostic_level_{student_id}_{topic_choice}"
selected_level = st.session_state.get(level_state_key, 1)
if selected_level > unlocked_level or selected_level < 1:
    selected_level = unlocked_level
    st.session_state[level_state_key] = selected_level

st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
level_columns = st.columns(4)
for level, column in enumerate(level_columns, start=1):
    with column:
        if level <= unlocked_level:
            button_label = f"Level {level} – {LEVELS[level]}"
        else:
            button_label = f"🔒 Level {level} – {LEVELS[level]}"
        if st.button(
            button_label,
            key=f"diagnostic_level_button_{student_id}_{topic_choice}_{level}",
            disabled=level > unlocked_level,
            type="primary" if level == selected_level else "secondary",
            use_container_width=True,
        ):
            st.session_state[level_state_key] = level
            st.rerun()

if progress["mastery_status"] == "Expert Mastery":
    st.success(f"🏆 Expert Mastery achieved in {topic_choice}.")
else:
    st.caption(
        f"Unlocked through Level {unlocked_level} · "
        "Score 9/10 or higher to unlock the next level."
    )

selected_level = st.session_state.get(level_state_key, selected_level)
questions = list(QUIZ_BANK[topic_choice][selected_level])
question_pool_ids = {question["id"] for question in questions}
seen_ids = set(progress["seen_questions"].get(str(selected_level), []))
reset_question_cycle = question_pool_ids.issubset(seen_ids)
random.shuffle(questions)

active_state_key = f"diagnostic_active_{student_id}_{topic_choice}_{selected_level}"
active_quiz = st.session_state.get(active_state_key)
if not active_quiz:
    active_quiz = {
        "token": str(uuid.uuid4()),
        "questions": questions,
        "reset_question_cycle": reset_question_cycle,
    }
    st.session_state[active_state_key] = active_quiz
else:
    questions = active_quiz["questions"]

attempt_result_key = f"diagnostic_result_{student_id}_{topic_choice}_{selected_level}"
attempt_result = st.session_state.get(attempt_result_key)
attempt_submitted = bool(
    attempt_result
    and attempt_result.get("token") == active_quiz["token"]
)

st.markdown('<div class="learnai-card">', unsafe_allow_html=True)
st.markdown(f"""
<div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #f1f5f9; padding-bottom: 12px; margin-bottom: 18px;">
    <div>
        <h4 style="margin: 0; color: #0f172a; font-weight: 800;">📝 {topic_choice} · Level {selected_level} – {LEVELS[selected_level]} Challenge</h4>
        <div style="color: #64748b; font-size: 0.85rem; margin-top: 2px;">10 Diagnostic Questions • Multiple Choice • Instant AI Gap Analysis</div>
    </div>
    <div>
        <span class="badge badge-warning">Streak Multiplier: {multiplier}x Active</span>
    </div>
</div>
""", unsafe_allow_html=True)

with st.form(f"gamified_quiz_form_{active_quiz['token']}"):
    user_answers = []
    for idx, item in enumerate(questions):
        st.markdown(f"""
        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; padding: 14px 18px; margin-bottom: 14px;">
            <div style="display: flex; justify-content: space-between; margin-bottom: 6px;">
                <span style="font-weight: 800; color: #4f46e5; font-size: 0.85rem;">QUESTION {idx + 1} OF 10</span>
                <span style="background: #e0e7ff; color: #3730a3; padding: 2px 8px; border-radius: 8px; font-size: 0.72rem; font-weight: 700;">{item['topic']}</span>
            </div>
            <div style="font-size: 1rem; font-weight: 700; color: #0f172a; line-height: 1.5; margin-bottom: 10px;">
                {item['q']}
            </div>
        </div>
        """, unsafe_allow_html=True)

        user_answers.append(st.radio(
            label=f"q_{idx}_label",
            options=list(range(4)),
            index=None,
            format_func=lambda option, choices=item["options"]: (
                choices[option] if option is not None else "Select an answer"
            ),
            key=f"gamified_ans_{active_quiz['token']}_{idx}",
            label_visibility="collapsed",
            disabled=attempt_submitted,
        ))
        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)

    submit_quiz = st.form_submit_button(
        "⚡ Submit Challenge & Claim Gamified XP",
        use_container_width=True,
        type="primary",
        disabled=attempt_submitted,
    )

if submit_quiz and any(answer is None for answer in user_answers):
    st.error("Please answer all 10 questions before submitting.")
elif submit_quiz:
    correct_count = sum(
        answer == question["ans"]
        for answer, question in zip(user_answers, questions)
    )
    weak_areas = [
        question["topic"]
        for answer, question in zip(user_answers, questions)
        if answer != question["ans"]
    ]
    pct = round((correct_count / 10) * 100, 1)
    weak_str = ", ".join(dict.fromkeys(weak_areas)) if weak_areas else "None! Complete Mastery."

    base_xp = correct_count * 30
    streak_bonus = int(base_xp * (multiplier - 1.0))
    flawless_bonus = 25 if correct_count == 10 else 0
    total_xp_awarded = base_xp + streak_bonus + flawless_bonus

    if correct_count >= 9:
        feedback_text = (
            f"Level {selected_level} mastery: {pct}%. "
            + (
                "Expert Mastery achieved."
                if selected_level == 4
                else f"Level {selected_level + 1} unlocked."
            )
        )
    elif correct_count >= 7:
        feedback_text = (
            f"Level {selected_level} score: {pct}%. Keep practicing this level. "
            f"Focus on: {weak_str}."
        )
    else:
        feedback_text = (
            f"Level {selected_level} score: {pct}%. Revise these concepts before retrying: "
            f"{weak_str}."
        )

    try:
        saved_attempt = db.save_diagnostic_quiz_attempt(
            student_id=student_id,
            topic=topic_choice,
            level=selected_level,
            questions=questions,
            answers=user_answers,
            score=correct_count,
            total=10,
            weak_areas=weak_str,
            feedback=feedback_text,
            xp_earned=total_xp_awarded,
            attempt_token=active_quiz["token"],
            reset_question_cycle=active_quiz["reset_question_cycle"],
        )
    except (sqlite3.Error, ValueError) as error:
        st.error(f"Could not save this quiz attempt. No XP was credited: {error}")
        saved_attempt = None

    if saved_attempt:
        attempt_result = {
            "token": active_quiz["token"],
            "questions": questions,
            "answers": user_answers,
            "score": correct_count,
            "percentage": pct,
            "weak_areas": weak_str,
            "weak_topics": list(dict.fromkeys(weak_areas)),
            "base_xp": base_xp,
            "streak_bonus": streak_bonus,
            "flawless_bonus": flawless_bonus,
            "xp_earned": saved_attempt["xp_earned"],
            "progression": saved_attempt,
            "show_celebration": correct_count == 10 and not saved_attempt["duplicate"],
        }
        notification_status = ""
        notification_kind = ""

        if not saved_attempt["duplicate"]:
            delivery = send_to_linked_parents(
                student_id,
                send_quiz_progress_email,
                student_name=student["name"],
                quiz_name=f"{topic_choice} · Level {selected_level} – {LEVELS[selected_level]}",
                score=correct_count,
                total=10,
                percentage=pct,
            )
            if not delivery["linked"]:
                notification_status = "No registered parent email is linked to this account, so no quiz notification was sent."
                notification_kind = "info"
            elif delivery["failed"]:
                notification_status = (
                    "Quiz results were saved, but one or more linked guardian "
                    "notifications could not be delivered."
                )
                notification_kind = "warning"
            else:
                notification_status = "Quiz progress update sent to linked guardians."
                notification_kind = "success"

        attempt_result["notification_status"] = notification_status
        attempt_result["notification_kind"] = notification_kind
        st.session_state[attempt_result_key] = attempt_result
        progress = db.get_quiz_progress(student_id, topic_choice)
        if not saved_attempt["duplicate"]:
            st.rerun()

if attempt_result and attempt_result.get("token") == active_quiz["token"]:
    if (
        attempt_result.get("show_celebration")
        and st.session_state.get("last_quiz_celebration") != active_quiz["token"]
    ):
        st.balloons()
        st.session_state["last_quiz_celebration"] = active_quiz["token"]

    questions = attempt_result["questions"]
    user_answers = attempt_result["answers"]
    correct_count = attempt_result["score"]
    pct = attempt_result["percentage"]
    weak_str = attempt_result["weak_areas"]
    weak_areas = attempt_result["weak_topics"]
    base_xp = attempt_result["base_xp"]
    streak_bonus = attempt_result["streak_bonus"]
    flawless_bonus = attempt_result["flawless_bonus"]
    total_xp_awarded = attempt_result["xp_earned"]
    progression = attempt_result["progression"]

    st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
    st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>📊 Diagnostic Assessment & Rewards Report</h3>", unsafe_allow_html=True)
    if attempt_result.get("notification_status"):
        getattr(st, attempt_result["notification_kind"])(attempt_result["notification_status"])

    for idx, item in enumerate(questions):
        selected_opt = user_answers[idx]
        is_correct = selected_opt == item["ans"]
        if is_correct:
            st.markdown(f"""
            <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 10px; padding: 12px 16px; margin-bottom: 8px;">
                <b style="color: #166534;">✅ Question {idx + 1}: Correct!</b>
                <div style="color: #15803d; font-size: 0.85rem; margin-top: 4px;">Correct Answer: <b>{item['options'][item['ans']]}</b><br>💡 <b>Concept ({item['topic']}):</b> {item['expl']}</div>
            </div>
            """, unsafe_allow_html=True)
        else:
            chosen_text = item["options"][selected_opt]
            correct_text = item["options"][item["ans"]]
            st.markdown(f"""
            <div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 10px; padding: 12px 16px; margin-bottom: 8px;">
                <b style="color: #991b1b;">❌ Question {idx + 1}: Incorrect.</b>
                <div style="color: #7f1d1d; font-size: 0.85rem; margin-top: 4px;">
                    Your Answer: <s>{chosen_text}</s><br>
                    Correct Answer: <b style="color: #166534;">{correct_text}</b><br>
                    💡 <b>Intuition:</b> {item['expl']}
                </div>
            </div>
            """, unsafe_allow_html=True)

    if correct_count >= 9 and selected_level == 4:
        st.markdown(f"""
        <div style="background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%); border: 2px solid #f59e0b; border-radius: 14px; padding: 20px; text-align: center; margin: 16px 0;">
            <div style="font-size: 42px;">🏆</div>
            <h2 style="color: #92400e; margin: 6px 0; font-weight: 900;">EXPERT MASTERY ACHIEVED!</h2>
            <div style="color: #b45309; font-weight: 700; font-size: 1.1rem;">Score: {correct_count}/10 ({pct}%)</div>
            <p style="color: #78350f; font-size: 0.9rem; margin-top: 4px;">This track's Level 4 mastery is saved to your progress.</p>
        </div>
        """, unsafe_allow_html=True)
    elif correct_count >= 9:
        st.markdown(f"""
        <div style="background: #f0fdf4; border: 2px solid #86efac; border-radius: 14px; padding: 20px; text-align: center; margin: 16px 0;">
            <div style="font-size: 38px;">💎</div>
            <h3 style="color: #166534; margin: 6px 0; font-weight: 800;">LEVEL {selected_level + 1} UNLOCKED!</h3>
            <div style="color: #15803d; font-weight: 700; font-size: 1.05rem;">Score: {correct_count}/10 ({pct}%)</div>
        </div>
        """, unsafe_allow_html=True)
    elif correct_count >= 7:
        st.markdown(f"""
        <div style="background: #f0fdf4; border: 2px solid #86efac; border-radius: 14px; padding: 20px; text-align: center; margin: 16px 0;">
            <div style="font-size: 38px;">💎</div>
            <h3 style="color: #166534; margin: 6px 0; font-weight: 800;">LEVEL {selected_level} PRACTICE RECOMMENDED</h3>
            <div style="color: #15803d; font-weight: 700; font-size: 1.05rem;">Score: {correct_count}/10 ({pct}%) · Next level stays locked</div>
            <div style="color: #166534; font-size: 0.85rem; margin-top: 4px;">Targeted Practice Areas: <b>{weak_str}</b></div>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.markdown(f"""
        <div style="background: #fffbeb; border: 2px solid #fde68a; border-radius: 14px; padding: 20px; text-align: center; margin: 16px 0;">
            <div style="font-size: 38px;">⚡</div>
            <h3 style="color: #92400e; margin: 6px 0; font-weight: 800;">GROWTH OPPORTUNITY DIAGNOSED</h3>
            <div style="color: #b45309; font-weight: 600; font-size: 0.95rem;">Score: {correct_count}/10 ({pct}%)</div>
            <div style="color: #78350f; font-size: 0.85rem; margin-top: 4px;">Targeted Growth Areas: <b>{weak_str}</b></div>
        </div>
        """, unsafe_allow_html=True)

    st.markdown(f"""
    <div style="background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 16px 20px; margin-bottom: 20px;">
        <h4 style="color: #0f172a; margin: 0 0 10px 0; font-weight: 800;">⚡ Gamification XP Reward Breakdown</h4>
        <div style="display: flex; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid #f1f5f9; font-size: 0.9rem;">
            <span style="color: #475569;">Base Accuracy Score ({correct_count} correct x 30 XP):</span>
            <b style="color: #0f172a;">+{base_xp} XP</b>
        </div>
        <div style="display: flex; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid #f1f5f9; font-size: 0.9rem;">
            <span style="color: #475569;">Active Streak Boost ({multiplier}x multiplier):</span>
            <b style="color: #d97706;">+{streak_bonus} XP</b>
        </div>
        <div style="display: flex; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid #f1f5f9; font-size: 0.9rem;">
            <span style="color: #475569;">Flawless Run Bonus:</span>
            <b style="color: #059669;">+{flawless_bonus} XP</b>
        </div>
        <div style="display: flex; justify-content: space-between; padding: 10px 0 0 0; font-size: 1.1rem;">
            <span style="font-weight: 800; color: #4f46e5;">TOTAL XP CREDITED TO ACCOUNT:</span>
            <b style="color: #4f46e5; font-size: 1.25rem;">⚡ +{total_xp_awarded} XP</b>
        </div>
    </div>
    """, unsafe_allow_html=True)

    if progression.get("mastery_status") == "Expert Mastery":
        st.success("Expert Mastery is permanently recorded for this track.")

    col_btn1, col_btn2 = st.columns(2)
    with col_btn1:
        if st.button("🏆 Check Updated Global Leaderboard", use_container_width=True, type="primary"):
            st.switch_page("views/assignments_gamification.py")
    with col_btn2:
        if st.button("🤖 Ask AI Tutor About Weak Areas", use_container_width=True, type="secondary"):
            if weak_areas:
                topics = ", ".join(weak_areas)
                st.session_state["chat_initial_prompt"] = (
                    f"I got these {topic_choice}, Level {selected_level} topics incorrect: {topics}. "
                    "Please explain each one in simple language with a practical example."
                )
            else:
                st.session_state["chat_initial_prompt"] = (
                    f"I completed Level {selected_level} of {topic_choice} without any weak areas. "
                    "Give me a short challenge to reinforce what I learned."
                )
            try:
                st.switch_page("views/ai_tutor.py")
            except StreamlitAPIException as error:
                st.error(f"Could not open the AI Tutor page: {error}")

    if st.button(
        "↻ Retry This Level",
        key=f"diagnostic_retry_{student_id}_{topic_choice}_{selected_level}",
        use_container_width=True,
    ):
        retry_questions = list(QUIZ_BANK[topic_choice][selected_level])
        retry_question_ids = {question["id"] for question in retry_questions}
        retry_seen_ids = set(progress["seen_questions"].get(str(selected_level), []))
        retry_question_cycle = retry_question_ids.issubset(retry_seen_ids)
        random.shuffle(retry_questions)
        st.session_state[active_state_key] = {
            "token": str(uuid.uuid4()),
            "questions": retry_questions,
            "reset_question_cycle": retry_question_cycle,
        }
        st.session_state.pop(attempt_result_key, None)
        st.rerun()

st.markdown('</div>', unsafe_allow_html=True)

# -------------------------------------------------------------
# DIAGNOSTIC ASSESSMENT HISTORY
# -------------------------------------------------------------
st.markdown("<div style='height: 20px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>📜 Diagnostic Assessment History</h3>", unsafe_allow_html=True)

history = db.get_student_assessments(student_id)
if not history:
    st.info("No assessments completed yet. Take your first quiz above to build your record!")
else:
    for item in history:
        badge_style = "badge-success" if item["percentage"] >= 70 else "badge-warning"
        level_label = (
            f"Level {item['level']} – {LEVELS[item['level']]}"
            if item["level"] in LEVELS
            else "Legacy diagnostic"
        )
        mastery_label = (
            " · Expert Mastery"
            if item["mastery_status"] == "Expert Mastery"
            else ""
        )
        st.markdown(f"""
        <div class="learnai-card" style="margin-bottom: 10px;">
            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                <div>
                    <h5 style="margin: 0; color: #0f172a; font-weight: 700;">{item['topic']}</h5>
                    <div style="color: #64748b; font-size: 0.8rem; margin-top: 2px;">
                        {level_label}{mastery_label} · Taken on: {str(item.get('taken_at', ''))[:16]} · Score: <b>{item['score']}/{item['total']}</b>
                    </div>
                </div>
                <div style="text-align: right;">
                    <span class="badge {badge_style}">{item['percentage']}% Accuracy</span>
                </div>
            </div>
            <div style="color: #475569; font-size: 0.86rem; margin-top: 8px; line-height: 1.4;">
                {item.get('feedback', '')} · +{item.get('xp_earned', 0)} XP
            </div>
        </div>
        """, unsafe_allow_html=True)
