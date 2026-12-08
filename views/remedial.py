import sqlite3

import streamlit as st
from urllib.parse import parse_qs, urlparse
import re

from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.learning_insights import detect_course_quiz_weakness
import database.data as db


def _youtube_embed_url(url: str) -> str | None:
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    video_id = None
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [None])[0]
        elif parsed.path.startswith("/embed/"):
            video_id = parsed.path.split("/")[2]
        elif parsed.path.startswith("/shorts/"):
            video_id = parsed.path.split("/")[2]
    elif host in ("youtu.be", "www.youtu.be"):
        video_id = parsed.path.lstrip("/").split("/")[0]
    if video_id and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
        return f"https://www.youtube.com/embed/{video_id}"
    return None


apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to access remedial learning.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

student_id = st.session_state["user"]["id"]
st.session_state.pop("remedial_topic_id", None)

st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <h2 style="margin: 0; color: #0f172a; font-weight: 800;">🩹 Remedial Learning</h2>
    <p style="color: #475569; font-size: 0.95rem; margin-top: 6px; margin-bottom: 0;">
        Personalized re-teaching for topics where your quiz answers show
        repeated misses. Lessons build from Basic to Advanced, and each
        level ends with a quick understanding check.
    </p>
</div>
""", unsafe_allow_html=True)

LEVEL_LABELS = {1: "Basic", 2: "Intermediate", 3: "Advanced"}


def _evidence_summary(evidence):
    if isinstance(evidence, dict):
        seen, missed = evidence.get("seen", 0), evidence.get("missed", 0)
        acc = evidence.get("accuracy")
        acc_txt = f", {acc}% accuracy" if acc is not None else ""
        return f"{missed} of {seen} questions missed{acc_txt}"
    if isinstance(evidence, list):
        return f"{len(evidence)} question(s) flagged for revision"
    return ""


def _render_lesson(plan, lesson):
    content = lesson.get("content") or {}
    st.markdown(f"### {lesson.get('title') or 'Lesson'}")
    st.caption(lesson.get("tagline") or "")
    for section in content.get("sections") or []:
        if not isinstance(section, dict):
            continue
        text = section.get("text") or ""
        if not text:
            continue
        if section.get("type") == "exercise":
            st.info(text)
        else:
            st.markdown(text)
    resources = content.get("resources") or []
    if resources:
        st.markdown("**Learning resources**")
        for res in resources:
            rtype = res.get("type", "link")
            title = res.get("title") or "Resource"
            url = res.get("url") or ""
            st.markdown(f"- **{rtype.title()}:** {title}")
            if url:
                st.link_button(f"Open {rtype}", url, key=f"res_{plan['id']}_{lesson['level']}_{abs(hash(title)) % 99999}")
                if rtype == "video":
                    embed = _youtube_embed_url(url)
                    if embed:
                        st.components.v1.iframe(embed, height=320)

    check = content.get("check") or {}
    options = check.get("options") or []
    if check.get("unavailable") or not options:
        st.caption("No understanding check is available for this level yet.")
        return
    st.markdown("**Understanding check** — answer to unlock the next level.")
    option_map = {str(o.get("id")): str(o.get("text", "")) for o in options}
    form_key = f"remedial_check_{plan['id']}_{lesson['level']}"
    with st.form(form_key):
        selected = st.radio(
            check.get("prompt", ""),
            options=list(option_map),
            format_func=lambda v, m=option_map: m.get(v, v),
            index=None,
            key=f"{form_key}_answer",
        )
        submitted = st.form_submit_button("Submit answer")
    if submitted:
        if selected is None:
            st.error("Please select an answer.")
        else:
            try:
                result = db.submit_remedial_check(
                    student_id, plan["id"], lesson["level"], selected)
            except (PermissionError, ValueError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.session_state[f"remedial_result_{plan['id']}_{lesson['level']}"] = result
                st.rerun()

    result = st.session_state.get(f"remedial_result_{plan['id']}_{lesson['level']}")
    if result:
        if result["passed"]:
            if result.get("plan_completed"):
                st.success("🎉 All remedial levels complete! Your understanding checks are done.")
            else:
                st.success(f"✅ Correct! Level {result['new_level']} ({LEVEL_LABELS.get(result['new_level'], '')}) is now unlocked.")
        else:
            st.warning("Not quite — review the explanation and try again.")
            st.caption(f"Correct answer: {option_map.get(result['correct_answer'], result['correct_answer'])}")
            if result.get("explanation"):
                st.caption(result["explanation"])


def _render_plan(plan):
    evidence_txt = _evidence_summary(plan.get("evidence"))
    with st.container(border=True):
        head1, head2 = st.columns([3, 1])
        with head1:
            badges = [f"Cycle {int(plan.get('cycle_count', 0)) + 1}"]
            if plan.get("topic_completed"):
                badges.append("🏆 Mastered")
            st.markdown(
                f"### 🩹 {plan['topic_title']}\n"
                f"*{plan['course_title']} • {plan.get('chapter_title', '')}*\n\n"
                f"`{' · '.join(badges)}`"
            )
        with head2:
            if plan["status"] == "lessons_completed":
                st.success("Retest ready")
            else:
                st.info(f"Level {plan['current_level']}/3")
        if evidence_txt:
            st.caption(f"Why revision: {evidence_txt} — flagged only after repeated misses.")

        # Level stepper
        cols = st.columns(3)
        for idx, spec_level in enumerate((1, 2, 3), start=1):
            done = plan["status"] == "lessons_completed" or plan["current_level"] > spec_level
            current = plan["status"] == "active" and plan["current_level"] == spec_level
            icon = "✅" if done else ("▶️" if current else "🔒")
            cols[idx - 1].markdown(
                f"**{icon} {LEVEL_LABELS[spec_level]}**\n\n*{('Done' if done else 'Current' if current else 'Locked')}*")

        lesson = next(
            (l for l in plan.get("lessons", [])
             if l["level"] == plan["current_level"]
             and l["cycle"] == plan.get("cycle_count", 0)),
            None,
        )
        if plan["status"] == "active" and lesson:
            st.divider()
            _render_lesson(plan, lesson)
        elif plan["status"] == "lessons_completed":
            st.caption(
                f"Cycle {int(plan.get('cycle_count', 0)) + 1} lessons are "
                "complete — take the fresh retest below to prove mastery."
            )
            _render_retest(plan)
        _render_history(plan)


def _render_retest(plan):
    try:
        retest = db.get_remedial_retest_for_student(student_id, plan["id"])
    except (PermissionError, sqlite3.Error) as error:
        st.error(str(error))
        return
    if retest is None:
        st.markdown("**Fresh retest** — 10 new questions on this topic. Score 8/10 or higher to master it.")
        if st.button(
            "📝 Generate Fresh Retest",
            key=f"gen_retest_{plan['id']}",
            type="primary",
        ):
            try:
                db.get_or_create_remedial_retest(student_id, plan["id"])
            except (PermissionError, ValueError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.rerun()
        return

    st.markdown(
        f"**{retest['title']}** — {len(retest['questions'])} questions, "
        f"pass at {retest['passing_pct']}%."
    )
    form_key = f"remedial_retest_{retest['id']}"
    with st.form(form_key):
        answers = {}
        for q in retest["questions"]:
            option_map = {str(o["id"]): str(o.get("text", "")) for o in q["options"]}
            answers[str(q["id"])] = st.radio(
                q["prompt"],
                options=list(option_map),
                format_func=lambda v, m=option_map: m.get(v, v),
                index=None,
                key=f"{form_key}_q{q['id']}",
            )
        submitted = st.form_submit_button("Submit retest")
    if submitted:
        if any(a is None for a in answers.values()):
            st.error("Please answer every question before submitting.")
        else:
            try:
                result = db.submit_remedial_quiz_attempt(
                    student_id, retest["id"], answers)
            except (PermissionError, ValueError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.session_state[f"remedial_retest_result_{retest['id']}"] = result
                st.rerun()

    result = st.session_state.get(f"remedial_retest_result_{retest['id']}")
    if result:
        if result["passed"]:
            st.success(
                f"🎉 Retest passed: {result['score']}/{result['total_marks']} "
                f"({result['percentage']}%)."
            )
            if result.get("topic_completed"):
                st.success(
                    "🏆 Topic mastered! Your course progress has been updated "
                    "and the next topic in the syllabus is now unlocked."
                )
        else:
            if result.get("new_cycle"):
                st.info(
                    f"🔁 A new personalized cycle (Cycle {result['new_cycle'] + 1}) "
                    "has started — fresh lessons targeting your latest misses are "
                    "ready above."
                )
            st.warning(
                f"Keep practicing: {result['score']}/{result['total_marks']} "
                f"({result['percentage']}%). You need {result['mastery_pct']}% to master this topic."
            )
        missed = sum(1 for f in result["feedback"] if not f["correct"])
        st.caption(f"{missed} question(s) to review — check the explanations below.")
        for f in result["feedback"]:
            if not f["correct"]:
                st.caption(f"Correct answer: {f['correct_answer']} — {f['explanation']}")


def _render_history(plan):
    """Retest history + teacher-review recommendation (display only —
    never blocks further cycles)."""
    try:
        history = db.get_remedial_attempt_history(student_id, plan["id"])
    except (PermissionError, sqlite3.Error):
        history = []
    if not history:
        return
    failed = sum(1 for h in history if not h["passed"])
    st.markdown("**Retest history**")
    for h in history:
        mark = "✅" if h["passed"] else "❌"
        st.caption(
            f"{mark} {h['score']}/{h['total_marks']} "
            f"({h['percentage']}%) — {h['attempted_at']}"
        )
    st.caption(f"{len(history)} attempt(s) • {failed} unsuccessful cycle(s)")
    if failed >= 3:
        st.warning(
            "🧑‍🏫 **Teacher review recommended** — after several "
            "unsuccessful cycles, consider asking your teacher or mentor "
            "to review this topic with you. You can keep learning "
            "through more cycles at any time."
        )


plans = db.get_student_remedial_plans(student_id)

st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>Your remedial plans</h3>", unsafe_allow_html=True)
if plans:
    for plan in plans:
        full = db.get_remedial_plan_for_student(student_id, plan["id"])
        # Upgrade the current level's lesson with Gemini once; failures
        # silently keep the deterministic fallback content.
        if full["status"] == "active":
            cur = full["current_level"]
            try:
                upgraded = db.upgrade_remedial_lesson(student_id, full["id"], cur)
            except Exception:
                upgraded = None
            if upgraded and upgraded.get("source") == "gemini":
                for lesson in full["lessons"]:
                    if (lesson["level"] == cur
                            and lesson["cycle"] == full.get("cycle_count", 0)):
                        lesson["content"] = upgraded["content"]
                        lesson["source"] = "gemini"
        _render_plan(full)
else:
    st.info("No remedial plans yet. When a topic quiz shows repeated misses, a plan can be started below.")

st.markdown("<div style='height: 16px;'></div>", unsafe_allow_html=True)
st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>Topics needing revision</h3>", unsafe_allow_html=True)

weakness = detect_course_quiz_weakness(student_id, use_gemini=False)
planned_topic_ids = {p["topic_id"] for p in plans}

if weakness["insufficient_data"]:
    st.info(weakness["insufficient_reason"])
elif not weakness["gaps"]:
    st.success("No topic currently meets the evidence threshold for remedial learning. Keep practicing!")
else:
    for gap in weakness["gaps"]:
        with st.container(border=True):
            st.markdown(f"**{gap['topic']}** — {gap['evidence']}")
            if gap["topic_id"] in planned_topic_ids:
                st.caption("A remedial plan already exists — see it above.")
            else:
                if st.button(
                    "🩹 Start Remedial Learning",
                    key=f"start_remedial_{gap['topic_id']}",
                ):
                    try:
                        db.get_or_create_remedial_plan(student_id, gap["topic_id"])
                    except (PermissionError, ValueError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.rerun()
