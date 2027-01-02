import streamlit as st
import importlib
import html
import json
import re
import sqlite3
from playground_examples import EXAMPLE_1, EXAMPLE_2, EXAMPLE_3, EXAMPLE_4, EXAMPLE_5
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.email_otp import send_lesson_completion_email
from utils.parent_notifications import send_to_linked_parents
from utils.code_runner import run_python_code_safely
from utils.formatting import fmt_marks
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
    try:
        return run_python_code_safely(code, timeout_seconds)
    except Exception as error:
        return {
            "returncode": None,
            "stdout": "",
            "stderr": (
                "The playground encountered a runtime error and did not execute "
                f"the code ({type(error).__name__})."
            ),
            "executed": False,
        }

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
get_topic_status = db.get_topic_status
get_topic_quiz_attempt_count = db.get_topic_quiz_attempt_count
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
                "Course topics are complete. Finish any required topic quizzes "
                "and the Final Exam to meet the certificate criteria."
            )

        # Course completion -> final exam gate (server-side source of truth)
        completion_status = None
        try:
            completion_status = db.get_course_completion_status(
                student_id, active_course["id"]
            )
        except (PermissionError, ValueError, sqlite3.Error) as error:
            st.error(f"Could not load course completion status: {error}")
            completion_status = {
                "eligible": False,
                "reason": "error",
                "remaining_topics": [],
                "remaining_count": 0,
                "total_topics": 0,
                "completed_topics": 0,
                "exam_paper": None,
            }

        st.markdown(
            "<h4 style='color: #0f172a; font-weight: 700; margin-top: 20px;'>"
            "🎓 Course Completion & Final Exam</h4>",
            unsafe_allow_html=True,
        )
        remaining_topics = list((completion_status or {}).get("remaining_topics") or [])
        remaining_count = int((completion_status or {}).get("remaining_count") or 0)
        total_topics = int((completion_status or {}).get("total_topics") or 0)
        completed_topics = int((completion_status or {}).get("completed_topics") or 0)
        course_exam_paper = (completion_status or {}).get("exam_paper")
        course_completion_eligible = bool((completion_status or {}).get("eligible"))

        if course_completion_eligible:
            st.success(
                "All course requirements are complete. You can complete the course and open the Final Exam."
            )
        else:
            if total_topics > 0:
                st.warning(
                    f"Course completion is locked. Passed topics: {completed_topics}/{total_topics}. "
                    f"Remaining items: {remaining_count}."
                )
            else:
                reason = (completion_status or {}).get("reason")
                detail = {
                    "course_incomplete": "Complete the course requirements first.",
                    "course_unavailable": "This course is not currently available.",
                    "not_enrolled": "Enroll in this course first.",
                }.get(reason, "You are not eligible for the Final Exam yet.")
                st.warning(f"Course completion is locked. {detail}")

            if remaining_topics:
                st.markdown("**Remaining topics/resources before Course Completion:**")
                for item in remaining_topics:
                    chapter = html.escape(str(item.get("chapter_title") or "Chapter"))
                    topic = html.escape(str(item.get("topic_title") or "Topic"))
                    reason = html.escape(str(item.get("reason") or "Incomplete"))
                    st.markdown(f"- **{chapter} / {topic}** — {reason}")
            elif (completion_status or {}).get("reason") == "topics_incomplete":
                st.info("Complete every topic, required resources, and topic quiz (8/10+) before the Final Exam.")

        open_exam_key = f"open_final_exam_{active_course['id']}"
        completion_click = False
        if course_completion_eligible:
            if course_exam_paper:
                completion_click = st.button(
                    "✅ Complete Course & Open Final Exam",
                    type="primary",
                    key=f"complete_course_open_exam_{active_course['id']}",
                    use_container_width=True,
                )
            else:
                st.info(
                    "All topics are complete, but the Final Exam is not published yet. "
                    "It will open here automatically after teacher publication."
                )
        else:
            st.button(
                "🔒 Complete Course & Open Final Exam",
                disabled=True,
                key=f"complete_course_locked_{active_course['id']}",
                use_container_width=True,
            )

        if completion_click:
            try:
                latest_status = db.get_course_completion_status(
                    student_id, active_course["id"]
                )
            except (PermissionError, ValueError, sqlite3.Error) as error:
                st.error(f"Could not verify course completion: {error}")
                latest_status = {"eligible": False, "exam_paper": None}
            latest_paper = (latest_status or {}).get("exam_paper")
            if not (latest_status or {}).get("eligible"):
                st.session_state.pop(open_exam_key, None)
                st.error("Course completion is not eligible yet. Please review the remaining items.")
                st.rerun()
            elif not latest_paper:
                st.session_state.pop(open_exam_key, None)
                st.info("The Final Exam is not published for this course yet.")
            else:
                st.session_state[open_exam_key] = True
                st.session_state["exam_scroll_course_id"] = active_course["id"]
                st.rerun()

        if st.session_state.get(open_exam_key) and not course_completion_eligible:
            # Session-state manipulation / stale state must not open exam.
            st.session_state.pop(open_exam_key, None)

        # Final Examination (published papers only; keys stay server-side)
        exam_paper = None
        try:
            exam_paper = db.get_published_exam_for_student(
                student_id, active_course["id"])
        except (PermissionError, sqlite3.Error) as error:
            st.error(f"Could not load the Final Exam: {error}")
        if exam_paper is None:
            # The DAO returns None both when no paper is published and when
            # the student is not yet eligible — distinguish the two so the
            # locked notice still appears for eligible-pending students.
            try:
                _paper_exists = db.get_published_exam_for_course(
                    active_course["id"]) is not None
            except sqlite3.Error:
                _paper_exists = False
            if _paper_exists:
                try:
                    _pre_elig = db.exam_course_eligible(
                        student_id, active_course["id"])
                except sqlite3.Error:
                    _pre_elig = {"eligible": False, "reason": "error"}
                if not _pre_elig.get("eligible"):
                    _reason = _pre_elig.get("reason")
                    _detail = {
                        "topics_incomplete": "Complete every topic in this course first.",
                        "course_incomplete": "Complete the course requirements first.",
                        "course_unavailable": "This course is not currently available.",
                        "not_enrolled": "Enroll in this course first.",
                    }.get(_reason, "You are not eligible for the Final Exam yet.")
                    st.info(f"🔒 Final Exam locked — {_detail}")
        if exam_paper:
            # Always show existing submission state; only show fresh exam form
            # after explicit Course Completion action or when resuming an
            # existing draft/retake/submission flow.
            try:
                exam_submission = db.get_student_exam_submission(
                    student_id, exam_paper["id"])
            except sqlite3.Error as _sub_err:
                st.error(f"Could not load your exam status: {_sub_err}")
                exam_submission = None
            _has_draft = False
            if not exam_submission:
                try:
                    attempts = db.get_exam_submission_attempts(student_id, exam_paper["id"])
                    _next = int(attempts[0]["attempt_no"]) + 1 if attempts else 1
                    _has_draft = db.get_exam_draft(student_id, exam_paper["id"], _next) is not None
                except Exception:
                    _has_draft = False
            _has_retake = False
            if exam_submission and exam_submission.get("status") == "approved":
                try:
                    _has_retake = db.get_exam_retake_authorization(student_id, exam_paper["id"]) is not None
                except sqlite3.Error:
                    _has_retake = False
            show_exam_panel = bool(
                st.session_state.get(open_exam_key)
                or exam_submission
                or _has_draft
                or _has_retake
            )
            if show_exam_panel:
                st.markdown(
                    "<h4 id='final-exam-panel' style='color: #0f172a; font-weight: 700; margin-top: 20px;'>"
                    "📝 Final Examination</h4>", unsafe_allow_html=True)
                st.caption("Course-mapped Final Exam (server-verified).")
            else:
                st.info("Course completion is confirmed. Click 'Complete Course & Open Final Exam' to open this course's Final Exam.")

            # A teacher-authorized retake re-opens the exam form for the next
            # attempt number; the previous approved result stays preserved.
            _retake_auth = None
            if (exam_submission
                    and exam_submission.get("status") == "approved"):
                try:
                    _retake_auth = db.get_exam_retake_authorization(
                        student_id, exam_paper["id"])
                except sqlite3.Error:
                    _retake_auth = None
            _next_attempt = (
                int(exam_submission.get("attempt_no") or 1) + 1
                if _retake_auth else 1)

            if show_exam_panel and exam_submission and not _retake_auth:
                status_label = {
                    "submitted": "Submitted — awaiting evaluation",
                    "evaluated": "Evaluated — awaiting teacher approval",
                    "approved": "Approved",
                }.get(exam_submission["status"], exam_submission["status"])
                if exam_submission.get("attempt_no", 1) > 1:
                    status_label += f" (attempt {exam_submission['attempt_no']})"
                st.caption(f"Status: {status_label}")
                if exam_submission["status"] == "approved":
                    st.markdown(
                        f"**Result:** {exam_submission['result']} — "
                        f"{fmt_marks(exam_submission['total_awarded'])}/"
                        f"{fmt_marks(exam_submission['total_max'])} marks "
                        f"({fmt_marks(exam_submission['percentage'])}%)"
                    )
                    if exam_submission.get("feedback"):
                        st.info(f"Teacher feedback: {exam_submission['feedback']}")
                    for question in exam_paper["questions"]:
                        answer = exam_submission["answers"].get(question["id"], {})
                        _qline = (
                            f"Q{question['position'] + 1}: "
                            f"{fmt_marks(answer.get('awarded_marks', 0))}/"
                            f"{fmt_marks(question['marks'])} marks"
                        )
                        _reason = answer.get("teacher_note") or answer.get(
                            "eval_detail")
                        if _reason:
                            _qline += f" — {html.escape(str(_reason)[:160])}"
                        st.caption(_qline)
                    try:
                        from utils.exam_result_pdf import build_exam_result_pdf
                        _stu = get_student_by_id(student_id) or {}
                        _qrows = [
                            {
                                **q,
                                "awarded_marks": exam_submission["answers"]
                                .get(q["id"], {}).get("awarded_marks"),
                            }
                            for q in exam_paper["questions"]
                        ]
                        _pdf = build_exam_result_pdf(
                            student_name=_stu.get("name", ""),
                            course_title=active_course["title"],
                            paper_title=exam_paper.get("title", "Final Exam"),
                            total_awarded=exam_submission["total_awarded"],
                            total_max=exam_submission["total_max"],
                            percentage=exam_submission["percentage"],
                            result=exam_submission["result"],
                            feedback=exam_submission.get("feedback") or "",
                            exam_date=str(exam_submission.get("submitted_at") or "")[:10],
                            approved_at=str(exam_submission.get("approved_at") or ""),
                            questions=_qrows,
                        )
                        st.download_button(
                            "📄 Download Final Exam Result PDF",
                            data=_pdf,
                            mime="application/pdf",
                            file_name=f"final_exam_result_{exam_paper['id']}.pdf",
                            key=f"exam_pdf_{exam_paper['id']}",
                        )
                    except Exception as _pdf_error:
                        st.caption(f"Result PDF unavailable: {_pdf_error}")
                else:
                    st.info(
                        "Your answers are locked and are being reviewed by the "
                        "teacher. Marks and feedback will appear only after approval."
                    )
                    for question in exam_paper["questions"]:
                        answer = exam_submission["answers"].get(question["id"], {})
                        st.caption(
                            f"Q{question['position'] + 1}: "
                            f"{html.escape(str(answer.get('student_answer') or '(blank)')[:180])}"
                        )
            elif show_exam_panel:
                try:
                    eligibility = db.exam_course_eligible(
                        student_id, active_course["id"])
                except sqlite3.Error as error:
                    st.error(f"Could not check exam eligibility: {error}")
                    eligibility = {"eligible": False, "reason": "error"}
                if not eligibility.get("eligible"):
                    # Server-side guard: stale session-state/open button cannot bypass.
                    st.session_state.pop(open_exam_key, None)
                    reason = eligibility.get("reason")
                    detail = {
                        "topics_incomplete": "Complete every topic in this course first.",
                        "course_incomplete": "Complete the course requirements first.",
                        "course_unavailable": "This course is not currently available.",
                        "not_enrolled": "Enroll in this course first.",
                    }.get(reason, "You are not eligible for the Final Exam yet.")
                    st.info(f"🔒 Final Exam locked — {detail}")
                    remaining = list((eligibility or {}).get("remaining_topics") or [])
                    if remaining:
                        st.markdown("**Remaining topics/resources:**")
                        for item in remaining:
                            chapter = html.escape(str(item.get("chapter_title") or "Chapter"))
                            topic = html.escape(str(item.get("topic_title") or "Topic"))
                            why = html.escape(str(item.get("reason") or "Incomplete"))
                            st.markdown(f"- **{chapter} / {topic}** — {why}")
                else:
                    st.caption(
                        "This is a one-time 70-mark Final Exam per attempt. "
                        "Answer every question; subjective answers are "
                        "AI-suggested and then teacher-approved before "
                        "results are published."
                        + (f" A retake was authorized — this is attempt "
                           f"{_next_attempt}." if _retake_auth else "")
                    )
                    # Exam session monitoring: camera/mic consent + tab-switch
                    # signals are logged for teacher review (never auto-penalty).
                    try:
                        from utils.exam_proctor import exam_proctor_component
                        _proctor_events = exam_proctor_component(
                            key=f"proctor_{exam_paper['id']}_{_next_attempt}")
                        _seen_key = (
                            f"proctor_seen_{exam_paper['id']}_{_next_attempt}")
                        _seen = st.session_state.get(_seen_key, 0)
                        if len(_proctor_events) > _seen:
                            _new_events = _proctor_events[_seen:]
                            db.record_exam_proctoring_events(
                                student_id, exam_paper["id"], _new_events)
                            st.session_state[_seen_key] = len(_proctor_events)
                            # Phase 3: active student-facing warning when a
                            # suspicious signal (tab switch / focus loss /
                            # exit) is reported during the live exam.
                            if any(
                                isinstance(e, dict)
                                and e.get("type") in db._SUSPICIOUS_PROCTORING_TYPES
                                for e in _new_events
                            ):
                                st.warning(
                                    "⚠️ Exam monitoring: unusual activity "
                                    "detected (tab switch, focus loss or "
                                    "window exit). This has been logged for "
                                    "teacher review — please stay on the "
                                    "exam window."
                                )
                    except Exception as _proctor_error:
                        st.caption(f"Session monitoring unavailable: {_proctor_error}")
                    # ---- Timed exam session: draft-owned timer, autosave,
                    # one question at a time, palette, early submit ----
                    _paper_id = exam_paper["id"]
                    _questions = exam_paper["questions"]
                    try:
                        _draft = db.get_or_create_exam_draft(
                            student_id, _paper_id)
                    except (PermissionError, ValueError, sqlite3.Error) as _derr:
                        st.error(str(_derr))
                        _draft = None
                    if _draft:
                        _att = _draft["attempt_no"]
                        _draft_data = db.get_exam_draft(
                            student_id, _paper_id, _att) or {"answers": {}}
                        _marked_key = f"exam_marked_{_paper_id}_{_att}"
                        if _marked_key not in st.session_state:
                            st.session_state[_marked_key] = {
                                qid for qid, a in
                                _draft_data["answers"].items()
                                if a.get("marked")}
                        # Seed widget state from autosaved answers once per
                        # attempt — retakes always start blank.
                        for _q in _questions:
                            _wkey = (f"exam_ans_{_paper_id}_{_att}_"
                                     f"{_q['id']}")
                            if _wkey not in st.session_state:
                                _saved = _draft_data["answers"].get(
                                    _q["id"], {}).get("answer", "")
                                if _q["qtype"] == "mcq":
                                    st.session_state[_wkey] = (
                                        _saved if _saved in (
                                            _q.get("options") or [])
                                        else None)
                                else:
                                    st.session_state[_wkey] = _saved
                        _idx_key = f"exam_idx_{_paper_id}_{_att}"
                        if _idx_key not in st.session_state:
                            st.session_state[_idx_key] = 0
                        _n = len(_questions)

                        def _collect_exam():
                            payload = {}
                            for _q in _questions:
                                _val = st.session_state.get(
                                    f"exam_ans_{_paper_id}_{_att}_{_q['id']}")
                                payload[_q["id"]] = {
                                    "answer": "" if _val is None else str(_val),
                                    "marked": _q["id"] in st.session_state.get(
                                        _marked_key, set()),
                                }
                            return payload

                        def _flat_exam(payload):
                            return {
                                str(k): v["answer"] for k, v in payload.items()}

                        def _remaining_seconds():
                            try:
                                dl = datetime.strptime(
                                    str(_draft["deadline"])[:19],
                                    "%Y-%m-%d %H:%M:%S").replace(
                                    tzinfo=timezone.utc)
                                return (dl - datetime.now(timezone.utc)
                                        ).total_seconds()
                            except (ValueError, TypeError):
                                return None

                        _saved_snap_key = f"exam_snap_{_paper_id}_{_att}"
                        _done_key = f"exam_done_{_paper_id}_{_att}"

                        @st.fragment(run_every=15)
                        def _exam_session_tick():
                            if st.session_state.get(_done_key):
                                return
                            _payload = _collect_exam()
                            _snap = json.dumps(
                                _payload, sort_keys=True, default=str)
                            if _snap != st.session_state.get(_saved_snap_key):
                                try:
                                    db.save_exam_draft_answers(
                                        student_id, _paper_id, _att, _payload)
                                    st.session_state[_saved_snap_key] = _snap
                                except (PermissionError, ValueError,
                                        sqlite3.Error):
                                    pass
                            _rem = _remaining_seconds()
                            if _rem is not None and _rem <= 0:
                                st.caption(
                                    "⌛ Time expired — submitting your "
                                    "saved answers…")
                                try:
                                    db.submit_exam_attempt(
                                        student_id, _paper_id,
                                        _flat_exam(_payload))
                                    st.session_state[_done_key] = True
                                    st.session_state[_saved_snap_key] = _snap
                                    st.rerun()
                                except Exception as _auto_err:
                                    st.error(
                                        "Automatic submission could not be "
                                        f"completed: {_auto_err} Your saved "
                                        "answers are preserved — please try "
                                        "'Submit Final Exam' or contact "
                                        "your teacher.")
                                return
                            if _rem is not None:
                                _mm = int(_rem // 60)
                                _ss = int(_rem % 60)
                                _warn = " 🔴" if _rem < 300 else ""
                                st.caption(
                                    f"⏱️ {_mm:02d}:{_ss:02d} remaining{_warn}")

                        _exam_session_tick()

                        # ---- Question palette ----
                        _marked = st.session_state.get(_marked_key, set())
                        _cur = st.session_state.get(_idx_key, 0)
                        st.markdown(
                            '<div id="exam-palette-marker"></div>',
                            unsafe_allow_html=True,
                        )
                        _cols = st.columns(7)
                        for _i, _q in enumerate(_questions):
                            _qid = _q["id"]
                            _ans = st.session_state.get(
                                f"exam_ans_{_paper_id}_{_att}_{_qid}")
                            _answered = bool(str(_ans or "").strip())
                            if _i == _cur:
                                _label = f"▶{_i + 1}"
                            elif _qid in _marked:
                                _label = f"🟡{_i + 1}"
                            elif _answered:
                                _label = f"🟢{_i + 1}"
                            else:
                                _label = f"⚪{_i + 1}"
                            with _cols[_i % 7]:
                                if st.button(
                                        _label,
                                        key=f"pal_{_paper_id}_{_att}_{_qid}",
                                        help=("current" if _i == _cur else
                                              ("marked" if _qid in _marked
                                               else ("answered" if _answered
                                                     else "unanswered")))):
                                    st.session_state[_idx_key] = _i
                                    st.rerun()

                        # ---- Current question ----
                        _q = _questions[_cur]
                        st.markdown(
                            f"**Question {_cur + 1} of {_n}** "
                            f"[{_q['qtype'].upper()} — {_q['marks']}m]"
                        )
                        st.markdown(
                            f"{html.escape(_q['prompt'])}")
                        _wkey = f"exam_ans_{_paper_id}_{_att}_{_q['id']}"
                        if _q["qtype"] == "mcq" and _q.get("options"):
                            st.radio(
                                "Select one answer",
                                options=_q["options"],
                                index=None,
                                key=_wkey,
                                label_visibility="collapsed")
                        else:
                            st.text_area(
                                "Your answer",
                                height=160,
                                key=_wkey,
                                label_visibility="collapsed")
                        _mcol1, _mcol2 = st.columns([1, 4])
                        with _mcol1:
                            _is_marked = _q["id"] in _marked
                            if st.button(
                                    ("🔖 Unmark" if _is_marked
                                     else "🔖 Mark for review"),
                                    key=f"mark_{_paper_id}_{_att}_{_q['id']}"):
                                if _is_marked:
                                    _marked.discard(_q["id"])
                                else:
                                    _marked.add(_q["id"])
                                st.session_state[_marked_key] = _marked
                                st.rerun()
                        with _mcol2:
                            st.markdown('<div id="exam-nav-marker"></div>', unsafe_allow_html=True)
                            _b1, _b2, _b3 = st.columns([1, 1, 2])
                            with _b1:
                                if st.button("⬅️ Previous",
                                             disabled=_cur == 0,
                                             key=f"prev_{_paper_id}_{_att}"):
                                    st.session_state[_idx_key] = _cur - 1
                                    st.rerun()
                            with _b2:
                                if st.button("Next ➡️",
                                             disabled=_cur >= _n - 1,
                                             key=f"next_{_paper_id}_{_att}"):
                                    st.session_state[_idx_key] = _cur + 1
                                    st.rerun()
                            with _b3:
                                if st.button("💾 Save answers",
                                             key=f"save_{_paper_id}_{_att}"):
                                    try:
                                        _r = db.save_exam_draft_answers(
                                            student_id, _paper_id, _att,
                                            _collect_exam())
                                        st.session_state[_saved_snap_key] = (
                                            json.dumps(
                                                _collect_exam(),
                                                sort_keys=True,
                                                default=str))
                                        st.success(
                                            f"Answers saved ({_r['saved']} items).")
                                    except (PermissionError, ValueError,
                                            sqlite3.Error) as _serr:
                                        st.error(str(_serr))

                        # ---- Submission (early allowed with confirmation) ----
                        _confirm_key = f"exam_confirm_{_paper_id}_{_att}"
                        _payload = _collect_exam()
                        _blank = sum(
                            1 for v in _payload.values()
                            if not str(v["answer"]).strip())
                        if st.session_state.get(_confirm_key):
                            st.warning(
                                f"⚠️ {_blank} question(s) are unanswered. "
                                "Submitting now records them as blank — this "
                                "cannot be undone.")
                            _c1, _c2 = st.columns(2)
                            with _c1:
                                if st.button(
                                        "✅ Confirm & submit anyway",
                                        type="primary",
                                        key=f"confirm_sub_{_paper_id}_{_att}"):
                                    with st.spinner(
                                            "Submitting and evaluating..."):
                                        try:
                                            db.submit_exam_attempt(
                                                student_id, _paper_id,
                                                _flat_exam(_payload))
                                        except (PermissionError, ValueError,
                                                sqlite3.Error) as _suberr:
                                            st.error(str(_suberr))
                                        else:
                                            st.session_state[_done_key] = True
                                            st.success(
                                                "Final Exam submitted. "
                                                "Your result will appear "
                                                "after teacher approval.")
                                            st.rerun()
                            with _c2:
                                if st.button("↩️ Go back",
                                             key=f"cancel_sub_{_paper_id}_{_att}"):
                                    st.session_state.pop(_confirm_key, None)
                                    st.rerun()
                        elif st.button(
                                "📤 Submit Final Exam",
                                type="primary",
                                key=f"submit_{_paper_id}_{_att}"):
                            if _blank:
                                st.session_state[_confirm_key] = True
                                st.rerun()
                            else:
                                with st.spinner(
                                        "Submitting and evaluating..."):
                                    try:
                                        db.submit_exam_attempt(
                                            student_id, _paper_id,
                                            _flat_exam(_payload))
                                    except (PermissionError, ValueError,
                                            sqlite3.Error) as _suberr:
                                        st.error(str(_suberr))
                                    else:
                                        st.session_state[_done_key] = True
                                        st.success(
                                            "Final Exam submitted. Your "
                                            "result will appear after "
                                            "teacher approval.")
                                        st.rerun()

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
                        topic_status = topic.get("status", "locked")
                        quiz = topic.get("quiz")
                        quiz_started_key = f"quiz_started_{student_id}_{topic['id']}"
                        # Consolidate quiz session state before any locked-topic early
                        # return: only a quiz_pending topic with an active quiz may keep
                        # an in-session start flag. Clear stale/duplicate keys so session
                        # state cannot bypass server-side gating or revive a passed/
                        # locked/available quiz.
                        if quiz_started_key in st.session_state and not (
                            topic_status == "quiz_pending" and quiz
                        ):
                            del st.session_state[quiz_started_key]

                        # --- Locked topic ---------------------------------
                        if topic_status == "locked":
                            with st.expander(f"ðŸ”’ {topic['title']}", expanded=False):
                                st.info(
                                    "This topic is locked. Complete the previous "
                                    "topic and pass its quiz to unlock this topic."
                                )
                                st.caption("Status: Locked")
                            continue

                        quiz_started = bool(
                            topic_status == "quiz_pending"
                            and quiz
                            and st.session_state.get(quiz_started_key, False)
                        )
                        # Session-only UI state: started quiz means "in progress" for
                        # this browser session. DB status remains authoritative.
                        display_status = "in_progress" if (
                            topic_status == "quiz_pending" and quiz_started
                        ) else topic_status
                        # --- Status badges ---------------------------------
                        status_label = {
                            "available": "ðŸ“– Available",
                            "quiz_pending": "â³ Quiz Pending",
                            "in_progress": "ðŸ“ In Progress",
                            "passed": "âœ… Passed",
                        }.get(display_status, "â—‹")
                        status_caption = {
                            "available": "Learning content is ready. Complete it to open the quiz.",
                            "quiz_pending": "Your Learning Quiz is ready â€” answer every question to complete this topic.",
                            "in_progress": "Quiz in progress â€” your answers are being saved.",
                            "passed": "Topic completed. The next topic in the syllabus is unlocked.",
                        }.get(display_status, "")

                        # Auto-expand when a quiz is pending or started in session.
                        _expanded = display_status in ("quiz_pending", "in_progress")

                        expander_title = (
                            f"{status_label} {topic['title']}"
                            + (f"  Â·  {display_status.replace('_', ' ').title()}"
                               if display_status != "passed" else "")
                        )
                        with st.expander(expander_title, expanded=_expanded):
                            st.caption(status_caption)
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

                            # --- Resource completion tracking ---------------------------
                            resources = topic.get("resources", [])
                            resource_total = topic.get("resource_total_count", len(resources))
                            resource_completed = topic.get("resource_completed_count", 0)
                            if resources:
                                st.markdown("**Learning resources**")
                                enrollment_id = db.get_enrollment_id(
                                    student_id, active_course["id"]
                                )
                                for resource in resources:
                                    st.markdown('<div id="resource-row-marker"></div>', unsafe_allow_html=True)
                                    res_col1, res_col2 = st.columns([4, 1])
                                    with res_col1:
                                        cat_label = (
                                            f" ({resource.get('category', 'Uncategorized')})"
                                            if resource.get("category") else ""
                                        )
                                        st.markdown(
                                            f"**{resource['type'].title()}{cat_label}:** "
                                            f"{resource['title']}"
                                        )
                                        if resource["type"] in {"link", "video"} and resource["url"]:
                                            st.link_button(
                                                "Open learning resource", resource["url"]
                                            )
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
                                                file_name=resource["filename"]
                                                or "learning-resource",
                                                mime=resource["mime_type"]
                                                or "application/octet-stream",
                                                key=f"student_resource_{resource['id']}",
                                            )
                                        elif resource.get("content_text"):
                                            st.write(resource["content_text"])
                                    with res_col2:
                                        already = resource.get("completed", False)
                                        if already:
                                            st.caption("✅ Completed")
                                        elif enrollment_id and st.button(
                                            "Mark Completed",
                                            key=f"mark_resource_{resource['id']}",
                                        ):
                                            try:
                                                db.mark_topic_resource_completed(
                                                    student_id, enrollment_id, resource["id"]
                                                )
                                            except (
                                                PermissionError, ValueError, sqlite3.Error
                                            ) as error:
                                                st.error(str(error))
                                            else:
                                                st.rerun()

                                # Progress indicator
                                if resource_total > 0:
                                    pct = int(resource_completed * 100 / resource_total)
                                    st.progress(pct / 100)
                                    st.caption(
                                        f"Resources completed: "
                                        f"{resource_completed}/{resource_total} ({pct}%)"
                                    )

                            quiz = topic.get("quiz")
                            quiz_started_key = f"quiz_started_{student_id}_{topic['id']}"

                            # --- Quiz gating -------------------------------------------
                            if topic_status == "quiz_pending" and quiz:
                                if not st.session_state.get(quiz_started_key, False):
                                    st.info(
                                        "All learning resources completed. "
                                        "Click below to start the topic Learning Quiz."
                                    )
                                    if st.button(
                                        "Complete Topic & Start Quiz",
                                        key=f"start_quiz_{topic['id']}",
                                        type="primary",
                                    ):
                                        st.session_state[quiz_started_key] = True
                                        st.rerun()
                            elif topic_status == "available" and quiz:
                                missing = resource_total - resource_completed
                                if missing > 0:
                                    st.warning(
                                        f"Complete the remaining {missing} learning "
                                        f"resource(s) to unlock the topic quiz."
                                    )

                            st.markdown('<div id="topic-tutor-marker"></div>', unsafe_allow_html=True)
                            topic_col, tutor_col = st.columns(2)
                            with topic_col:
                                if quiz and not topic_status == "quiz_pending":
                                    st.caption(
                                        "Completion is recorded automatically when "
                                        "you pass this topic's quiz (the quiz's "
                                        "pass mark, e.g. 80% for 8/10)."
                                    )
                                    _attempts = get_topic_quiz_attempt_count(
                                        student_id, quiz["id"])
                                    if _attempts:
                                        st.caption(
                                            f"Previous attempt(s): {_attempts}. "
                                            "You may retake after a failed attempt."
                                        )
                                elif not quiz:
                                    completion_label = (
                                        "Mark topic incomplete"
                                        if topic["completed"]
                                        else "Mark topic complete (+25 XP)"
                                    )
                                    if st.button(
                                        completion_label,
                                        key=f"topic_complete_{topic['id']}",
                                    ):
                                        try:
                                            set_topic_completion(
                                                student_id, topic["id"],
                                                not topic["completed"]
                                            )
                                        except (
                                            PermissionError, ValueError, sqlite3.Error
                                        ) as error:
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

                            # --- Quiz form (only after starting) -----------------------
                            if quiz and st.session_state.get(quiz_started_key, False):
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
                                        quiz_submitted = st.form_submit_button(
                                            "Submit topic quiz"
                                        )
                                    if quiz_submitted:
                                        if any(
                                            answer is None
                                            for answer in selected_answers.values()
                                        ):
                                            st.error(
                                                "Please answer every question before "
                                                "submitting."
                                            )
                                        else:
                                            try:
                                                quiz_result = submit_topic_quiz_attempt(
                                                    student_id, quiz_data["id"],
                                                    selected_answers
                                                )
                                            except (
                                                PermissionError, ValueError,
                                                sqlite3.Error
                                            ) as error:
                                                st.error(str(error))
                                            else:
                                                st.session_state[
                                                    f"topic_quiz_result_{quiz_data['id']}"
                                                ] = quiz_result
                                                st.session_state[quiz_started_key] = False
                                                if quiz_result.get("remedial_eligible"):
                                                    st.session_state["remedial_topic_id"] = topic["id"]
                                                    st.switch_page("views/remedial.py")
                                                st.rerun()
                                    previous_result = st.session_state.get(
                                        f"topic_quiz_result_{quiz_data['id']}"
                                    )
                                    if previous_result:
                                        state_label = (
                                            "Quiz passed"
                                            if previous_result["passed"]
                                            else "Keep practicing"
                                        )
                                        st.info(
                                            f"{state_label}: "
                                            f"{previous_result['score']}/"
                                            f"{previous_result['total_marks']} "
                                            f"({previous_result['percentage']:.1f}%)."
                                        )
                                        if previous_result.get("topic_completed"):
                                            st.success(
                                                "🎉 Topic completed! The next topic "
                                                "in the syllabus is now unlocked."
                                            )
                                        elif (
                                            previous_result.get("passed")
                                            and not previous_result.get("topic_completed")
                                        ):
                                            st.caption(
                                                f"Quiz passed, but this topic completes "
                                                f"at {previous_result.get('mastery_pct', 80)}% "
                                                f"or higher."
                                            )
                                        for item in previous_result["feedback"]:
                                            if not item["correct"]:
                                                st.caption(
                                                    f"Review question "
                                                    f"{item['question_id']}: "
                                                    f"{item['explanation']}"
                                                )
                                        if not previous_result.get("passed"):
                                            st.warning(
                                                "Complete Remedial Learning (Basic → Intermediate → Advanced → Retest) "
                                                "to master this topic and unlock the next one."
                                            )
                                            if st.button(
                                                "🩹 Start Remedial Learning",
                                                key=f"quiz_fail_remedial_{topic['id']}",
                                                type="primary",
                                            ):
                                                st.session_state["remedial_topic_id"] = topic["id"]
                                                st.switch_page("views/remedial.py")

        has_converted_topic_outline = bool(
            active_course.get("course_type") == "legacy"
            and outline
            and any(chapter.get("topics") for chapter in outline)
        )
        for mod in (
            active_course['modules']
            if active_course.get("course_type") == "legacy"
            and not has_converted_topic_outline
            else []
        ):
            is_done = mod['id'] in completed_ids
            status_icon = "✅" if is_done else "⚪"

            with st.expander(f"{status_icon} Module {mod['id']}: {mod['title']} ({mod.get('duration', '')})", expanded=not is_done and mod['id'] == (completed_ids[-1] + 1 if completed_ids else 1)):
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

                # Preset code for this specific module - maps module_id directly to EXAMPLE_N
                _mid = mod.get("id", 1)
                if 1 <= _mid <= 30:
                    default_snippet = globals()[f"EXAMPLE_{_mid}"]
                else:
                    default_snippet = EXAMPLE_1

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
                            if output.get("executed") is False:
                                st.error(output["stderr"])
                            else:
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
