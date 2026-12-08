import streamlit as st
import importlib
import html
import re
import sqlite3
from urllib.parse import parse_qs, urlparse
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.email_otp import send_lesson_completion_email
from utils.parent_notifications import send_to_linked_parents
from utils.code_runner import run_python_code_safely
import database.data as db


def _youtube_embed_url(url: str) -> str | None:
    """Convert a YouTube page URL into an embeddable /embed/ URL."""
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


def _run_python_code_safely(code: str, timeout_seconds: int = 10):
    """Run student code via the screened sandbox runner in utils.code_runner."""
    return run_python_code_safely(code, timeout_seconds)

if not hasattr(db, "update_module_completion"):
    importlib.reload(db)

get_courses_for_student = db.get_courses_for_student
get_student_enrollments = db.get_student_enrollments
enroll_student_in_course = db.enroll_student_in_course
update_module_completion = db.update_module_completion
get_lesson_resources = db.get_lesson_resources
get_student_by_id = db.get_student_by_id
get_course_outline = db.get_course_outline
set_topic_completion = db.set_topic_completion
get_topic_quiz_for_student = db.get_topic_quiz_for_student
submit_topic_quiz_attempt = db.submit_topic_quiz_attempt
get_student_certificates = db.get_student_certificates

apply_custom_theme()
render_sidebar_header()

if not st.session_state.get("logged_in") or not st.session_state.get("user"):
    st.warning("🔒 Please sign in to view the course catalog.")
    if st.button("Proceed to Sign In"):
        st.session_state["logged_in"] = False
        st.rerun()
    st.stop()

student_id = st.session_state["user"]["id"]
lesson_notification = st.session_state.pop("lesson_completion_notification", None)
if lesson_notification:
    notification_level, notification_message = lesson_notification
    if notification_level == "warning":
        st.warning(notification_message)
    elif notification_level == "success":
        st.success(notification_message)
    else:
        st.info(notification_message)

all_courses = get_courses_for_student(student_id)
all_enrollments = get_student_enrollments(student_id)
enrollments = [
    enrollment
    for enrollment in all_enrollments
    if enrollment["is_active"] and enrollment["publication_status"] == "published"
]
enrolled_ids = {e["id"]: e for e in enrollments}

st.markdown("### 📚 Curriculum & Learning Tracks")
st.caption("Follow structured paths designed by industry practitioners. Track your module progress and gain real-world AI proficiency.")

# Tabs: "Active Learning" and "Explore Catalog"
tab_active, tab_catalog = st.tabs(["🎯 My Active Learning Tracks", "🌐 Explore All AI Tracks"])

with tab_active:
    if not enrollments:
        if all_enrollments:
            st.info(
                "Your enrollment history is preserved, but those courses are not "
                "currently published for learning. Contact your teacher or admin for access."
            )
        else:
            st.info("You haven't enrolled in any tracks yet. Head over to the 'Explore All AI Tracks' tab to get started!")
    else:
        # Check if a course was selected from dashboard
        selected_id = st.session_state.get("selected_course_id", enrollments[0]["id"])

        # Course selector
        course_titles = {e["id"]: f"{e['icon']} {e['title']}" for e in enrollments}
        active_course_id = st.selectbox(
            "Select Track to Learn:",
            options=list(course_titles.keys()),
            format_func=lambda cid: course_titles[cid],
            index=list(course_titles.keys()).index(selected_id) if selected_id in course_titles else 0
        )
        st.session_state["selected_course_id"] = active_course_id
        active_course = enrolled_ids[active_course_id]
        lesson_resources = get_lesson_resources(active_course["id"], student_id)

        course_meta = [
            f"**Level:** {html.escape(str(active_course['level']))}",
            f"**Duration:** {html.escape(str(active_course['duration']))}",
        ]
        details = active_course.get('program_code') or active_course.get('skill_track') or ''
        if details:
            course_meta.append(f"**Track:** {html.escape(str(details))}")
        if active_course.get('course_type') == 'academic':
            academic_bits = [
                active_course.get('academic_year') or '',
                active_course.get('semester_or_year') or '',
            ]
            if any(academic_bits):
                course_meta.append(
                    "**Academic:** " + " · ".join(
                        html.escape(str(part)) for part in academic_bits if str(part).strip()
                    )
                )
        st.markdown(
            f"### {html.escape(str(active_course['icon']))} {html.escape(str(active_course['title']))}\n"
            + "\n".join(f"- {item}" for item in course_meta)
            + f"\n\n{html.escape(str(active_course['description']))}"
        )

        st.progress(active_course['progress_pct'] / 100.0)

        course_has_certificate = any(
            item["course_id"] == active_course["id"]
            for item in get_student_certificates(student_id)
        )
        if active_course['progress_pct'] >= 100 and course_has_certificate:
            st.markdown("""
            <div style="background: linear-gradient(135deg, #fffbeb 0%, #fef3c7 100%); border: 2px solid #f59e0b; border-radius: 14px; padding: 18px 24px; margin-top: 14px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 14px;">
                <div style="display: flex; align-items: center; gap: 14px;">
                    <span style="font-size: 34px;">🏆</span>
                    <div>
                        <h4 style="color: #92400e; margin: 0; font-weight: 800;">Curriculum Fully Mastered (100%)!</h4>
                        <p style="color: #b45309; margin: 2px 0 0 0; font-size: 0.88rem;">
                            You have completed all modules. Your verified digital certificate of completion is ready.
                        </p>
                    </div>
                </div>
            </div>
            """, unsafe_allow_html=True)
            if st.button("🎓 View & Download Verified Certificate", type="primary", use_container_width=True, key="view_cert_banner_btn"):
                st.switch_page("views/certificates.py")
        elif active_course['progress_pct'] >= 100:
            st.info(
                "Course topics are complete. Finish any required topic quizzes to "
                "meet the certificate criteria."
            )

        st.markdown("<h4 style='color: #0f172a; font-weight: 700; margin-top: 20px;'>📖 Chapters, Topics & Lesson Modules</h4>", unsafe_allow_html=True)
        completed_ids = active_course['completed_modules']

        if active_course.get("course_type") in {"academic", "skill", "legacy"}:
            outline = get_course_outline(active_course["id"], student_id=student_id)
            for chapter in outline:
                with st.expander(f"Chapter: {chapter['title']}", expanded=False):
                    if chapter["description"]:
                        st.write(chapter["description"])
                    if chapter["learning_objectives"]:
                        st.markdown("**Chapter objectives**")
                        st.write(chapter["learning_objectives"])
                    for topic in chapter["topics"]:
                        if topic.get("locked"):
                            with st.expander(f"🔒 {topic['title']}", expanded=False):
                                st.info(
                                    "This topic is locked. Complete the previous "
                                    "topic and pass its quiz to unlock this topic."
                                )
                            continue
                        status = "✅" if topic["completed"] else "○"
                        with st.expander(f"{status} {topic['title']}", expanded=False):
                            if topic["description"]:
                                st.write(topic["description"])
                            if topic["learning_objectives"]:
                                st.markdown("**Learning objectives**")
                                st.write(topic["learning_objectives"])
                            if topic["notes"]:
                                st.markdown("**Study notes**")
                                st.markdown(topic["notes"])
                            if topic["important_concepts"]:
                                st.markdown("**Important concepts**")
                                st.write(topic["important_concepts"])

                            for resource in topic["resources"]:
                                st.markdown(f"**{resource['type'].title()}: {resource['title']}**")
                                if resource["type"] in {"link", "video"} and resource["url"]:
                                    st.link_button("Open learning resource", resource["url"])
                                    video_host = (
                                        urlparse(resource["url"]).hostname or ""
                                    ).casefold()
                                    if resource["type"] == "video" and (
                                        video_host == "youtu.be"
                                        or video_host == "youtube.com"
                                        or video_host.endswith(".youtube.com")
                                    ):
                                        embed_url = _youtube_embed_url(resource["url"])
                                        if embed_url:
                                            st.components.v1.iframe(embed_url, height=380)
                                        else:
                                            st.video(resource["url"])
                                elif resource["type"] == "document" and resource["content"]:
                                    st.download_button(
                                        "Download learning document",
                                        resource["content"],
                                        file_name=resource["filename"] or "learning-resource",
                                        mime=resource["mime_type"] or "application/octet-stream",
                                        key=f"student_resource_{resource['id']}",
                                    )
                                elif resource.get("content_text"):
                                    st.write(resource["content_text"])

                            quiz = topic.get("quiz")
                            topic_col, tutor_col = st.columns(2)
                            with topic_col:
                                if quiz:
                                    st.caption(
                                        "Completion is recorded automatically when "
                                        "you pass this topic's quiz (≥80% or the "
                                        "quiz's pass mark)."
                                    )
                                else:
                                    completion_label = (
                                        "Mark topic incomplete"
                                        if topic["completed"] else "Mark topic complete (+25 XP)"
                                    )
                                    if st.button(
                                        completion_label,
                                        key=f"topic_complete_{topic['id']}",
                                    ):
                                        try:
                                            set_topic_completion(
                                                student_id, topic["id"], not topic["completed"]
                                            )
                                        except (PermissionError, ValueError, sqlite3.Error) as error:
                                            st.error(str(error))
                                        else:
                                            student = get_student_by_id(student_id)
                                            if student:
                                                st.session_state["user"] = student
                                            st.rerun()
                            with tutor_col:
                                if st.button(
                                    "Ask AI Tutor about this topic",
                                    key=f"topic_tutor_{topic['id']}",
                                ):
                                    st.session_state["tutor_course_context"] = {
                                        "program": active_course.get("program_code"),
                                        "course": active_course["title"],
                                        "chapter": chapter["title"],
                                        "topic": topic["title"],
                                        "notes": topic["notes"],
                                    }
                                    st.switch_page("views/ai_tutor.py")
                                if st.button(
                                    "🩹 Remedial Learning",
                                    key=f"topic_remedial_{topic['id']}",
                                ):
                                    st.session_state["remedial_topic_id"] = topic["id"]
                                    st.switch_page("views/remedial.py")

                            if quiz:
                                try:
                                    quiz_data = get_topic_quiz_for_student(
                                        student_id, quiz["id"]
                                    )
                                except (PermissionError, sqlite3.Error) as error:
                                    st.error(str(error))
                                else:
                                    st.markdown(f"#### {quiz_data['title']}")
                                    with st.form(f"student_topic_quiz_{quiz_data['id']}"):
                                        selected_answers = {}
                                        for question in quiz_data["questions"]:
                                            option_map = {
                                                option["id"]: option["text"]
                                                for option in question["options"]
                                            }
                                            selected_answers[str(question["id"])] = st.radio(
                                                question["prompt"],
                                                options=list(option_map),
                                                format_func=lambda value, options=option_map: options[value],
                                                index=None,
                                                key=f"answer_{quiz_data['id']}_{question['id']}",
                                            )
                                        quiz_submitted = st.form_submit_button("Submit topic quiz")
                                    if quiz_submitted:
                                        if any(answer is None for answer in selected_answers.values()):
                                            st.error("Please answer every question before submitting.")
                                        else:
                                            try:
                                                quiz_result = submit_topic_quiz_attempt(
                                                    student_id, quiz_data["id"], selected_answers
                                                )
                                            except (PermissionError, ValueError, sqlite3.Error) as error:
                                                st.error(str(error))
                                            else:
                                                st.session_state[
                                                    f"topic_quiz_result_{quiz_data['id']}"
                                                ] = quiz_result
                                                st.rerun()
                                    previous_result = st.session_state.get(
                                        f"topic_quiz_result_{quiz_data['id']}"
                                    )
                                    if previous_result:
                                        state_label = "Quiz passed" if previous_result["passed"] else "Keep practicing"
                                        st.info(
                                            f"{state_label}: {previous_result['score']}/"
                                            f"{previous_result['total_marks']} "
                                            f"({previous_result['percentage']}%)."
                                        )
                                        if previous_result.get("topic_completed"):
                                            st.success(
                                                "🎉 Topic completed! The next topic "
                                                "in the syllabus is now unlocked."
                                            )
                                        elif previous_result.get("passed") and not previous_result.get("topic_completed"):
                                            st.caption(
                                                f"Quiz passed, but this topic completes "
                                                f"at {previous_result.get('mastery_pct', 80)}% or higher."
                                            )
                                        for item in previous_result["feedback"]:
                                            if not item["correct"]:
                                                st.caption(
                                                    f"Review question {item['question_id']}: "
                                                    f"{item['explanation']}"
                                                )

        for mod in active_course['modules']:
            is_done = mod['id'] in completed_ids
            status_icon = "✅" if is_done else "⚪"

            with st.expander(f"{status_icon} Module {mod['id']}: {mod['title']} ({mod['duration']})", expanded=not is_done and mod['id'] == (completed_ids[-1] + 1 if completed_ids else 1)):
                resource = lesson_resources.get(mod["id"])
                if resource:
                    st.markdown(f"**Learning Objectives:** {resource['objectives']}")
                    st.markdown("##### 📖 Detailed Study Notes")
                    st.markdown(resource["notes"])

                    st.markdown("##### 🎥 Watch Video Lecture")
                    st.caption(f"{resource['video_title']} · {resource['video_provider']}")
                    if resource["video_verified"]:
                        embed_url = _youtube_embed_url(resource["video_url"])
                        if embed_url:
                            st.components.v1.iframe(embed_url, height=380)
                        else:
                            st.video(resource["video_url"])
                    else:
                        st.info("No direct video link could be verified for this lesson. Use the topic-specific YouTube search below.")
                    st.link_button("Open on YouTube", resource["video_url"])
                else:
                    st.error(f"Lesson resources are missing for {active_course['title']}, module {mod['id']}.")

                # Preset code for this specific module
                default_snippet = f"""# Interactive Sandbox: {mod['title']}
import numpy as np

# Sample matrix vectorization demonstration
data = np.arange(1, 10).reshape((3, 3))
print("Original Matrix (3x3):\\n", data)
print("Row-wise Sum:", data.sum(axis=1))
print("Normalized Matrix (0 to 1):\\n", (data - data.min()) / (data.max() - data.min()))
"""

                st.markdown("##### 💻 Interactive Code Playground")
                user_code = st.text_area(
                    "Edit Python code:",
                    value=default_snippet,
                    key=f"code_box_{active_course['id']}_{mod['id']}",
                    height=160
                )

                col_run, col_mark = st.columns([1.5, 2.5])
                with col_run:
                    if st.button(
                        "▶️ Run Code",
                        key=f"run_{active_course['id']}_{mod['id']}",
                        help="Runs your code in a temporary child process with a timeout and isolated Python environment.",
                    ):
                        result = _run_python_code_safely(user_code)
                        st.session_state[f"code_output_{active_course['id']}_{mod['id']}"] = result
                    st.caption(
                        "Code runs in a screened child process: dangerous imports and file, "
                        "network, and process access are blocked, secrets are not exposed, "
                        "and a timeout is enforced. This is academic-level isolation, not a "
                        "hardened production sandbox."
                    )
                    output = st.session_state.get(f"code_output_{active_course['id']}_{mod['id']}")
                    if output:
                        if output.get("stdout"):
                            st.code(output["stdout"], language="python")
                        if output.get("stderr"):
                            st.code(output["stderr"], language="text")
                        if output.get("returncode") not in (0, None):
                            st.warning(f"Exit code: {output['returncode']}")

                with col_mark:
                    if is_done:
                        if st.button("Mark as Incomplete", key=f"unmark_{active_course['id']}_{mod['id']}", type="secondary"):
                            update_module_completion(student_id, active_course['id'], mod['id'], False)
                            st.rerun()
                    else:
                        if st.button("Complete Lesson (+25 XP) ✨", key=f"mark_{active_course['id']}_{mod['id']}"):
                            completion = update_module_completion(student_id, active_course['id'], mod['id'], True)
                            if completion and completion["newly_completed"]:
                                student = get_student_by_id(student_id)
                                if student:
                                    st.session_state["user"] = student
                                delivery = send_to_linked_parents(
                                    student_id,
                                    send_lesson_completion_email,
                                    student_name=student["name"],
                                    course_name=completion["course_title"],
                                    lesson_title=completion["module_title"],
                                    progress_pct=completion["progress_pct"],
                                    completed_at=completion["completed_at"],
                                )
                                if not delivery["linked"]:
                                    st.session_state["lesson_completion_notification"] = (
                                        "info",
                                        "Lesson completed, but no registered parent email is linked to this account.",
                                    )
                                elif delivery["failed"]:
                                    st.session_state["lesson_completion_notification"] = (
                                        "warning",
                                        "Lesson completion was saved, but one or more linked guardian notifications could not be delivered.",
                                    )
                                else:
                                    st.session_state["lesson_completion_notification"] = (
                                        "success",
                                        "Lesson completion update sent to linked guardians.",
                                    )
                                st.toast("🎉 Awesome progress! +25 XP awarded.")
                            st.rerun()

with tab_catalog:
    st.markdown("<h3 style='color: #0f172a; font-weight: 800;'>🔍 Browse Full AI Catalog</h3>", unsafe_allow_html=True)
    category_options = ["All Categories"] + sorted({
        course["category"] for course in all_courses if course.get("category")
    })
    cat_filter = st.selectbox("Filter by Category", category_options)

    filtered = [
        c for c in all_courses
        if cat_filter == "All Categories" or c["category"] == cat_filter
    ]
    academic_profile = db.get_student_academic_profile(student_id)
    if not academic_profile:
        st.info(
            "Complete your learner profile to see matching academic courses. "
            "Legacy and skill-based tracks remain available."
        )

    for course in filtered:
        is_enrolled = course["id"] in enrolled_ids or course.get("is_enrolled", False)
        meta_parts = [
            f"{html.escape(str(course.get('category') or 'General'))}",
            f"{html.escape(str(course.get('level') or 'Beginner'))}",
        ]
        st.markdown(
            f"### {html.escape(str(course['icon']))} {html.escape(str(course['title']))}\n"
            + " | ".join(f"**{part}**" for part in meta_parts)
            + f"\n\n{html.escape(str(course['description']))}\n\n"
            + f"**Duration:** {html.escape(str(course['duration']))}"
            + (f" • **Track:** {html.escape(str(course.get('program_code') or course.get('skill_track') or ''))}" if (course.get('program_code') or course.get('skill_track')) else "")
            + (f" • **Session:** {html.escape(str(course.get('academic_year') or ''))} · {html.escape(str(course.get('semester_or_year') or ''))}" if course.get('course_type') == 'academic' else "")
            + f" • **Teacher:** {html.escape(str(course.get('teacher_name') or 'LearnAI'))}"
        )

        col_cat1, col_cat2 = st.columns([1, 4])
        with col_cat1:
            if is_enrolled:
                st.success("✓ Already Enrolled")
            else:
                if st.button(f"Enroll Now 🚀", key=f"enroll_cat_{course['id']}", use_container_width=True):
                    try:
                        enroll_student_in_course(student_id, course["id"])
                    except (PermissionError, ValueError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.session_state["selected_course_id"] = course["id"]
                        st.toast(f"Enrolled in {course['title']}!")
                        st.rerun()
        st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
