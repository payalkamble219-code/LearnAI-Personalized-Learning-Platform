"""Teacher Final Examination studio (F1).

Teachers generate syllabus-aware 70-mark draft exam papers with Gemini,
review/edit every question (answer keys and marking guides stay hidden from
students), approve, and publish. Publishing retires the previous published
paper for the same course so exactly one live Final Exam exists per course.
"""

import html
import sqlite3

import streamlit as st

from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils import exam_gen
import database.data as db

apply_custom_theme()
render_sidebar_header()

st.markdown("""
<div class="hero-container" style="padding: 24px;">
    <div style="display: flex; align-items: center; gap: 14px;">
        <span style="font-size: 38px;">📝</span>
        <div>
            <h2 style="margin: 0; color: #0f172a; font-weight: 800;">Final Examinations</h2>
            <p style="color: #475569; font-size: 0.95rem; margin: 4px 0 0 0;">
                Generate, review, approve and publish the 70-mark Final Exam
                for each of your courses. Students see a paper only after it
                is published; answer keys and marking guides never leave this page.
            </p>
        </div>
    </div>
</div>
""", unsafe_allow_html=True)

teacher = st.session_state.get("teacher_user", {})
if not isinstance(teacher, dict) or type(teacher.get("id")) is not int:
    st.session_state["teacher_logged_in"] = False
    st.session_state["teacher_user"] = None
    st.error("Your instructor session is invalid. Please sign in again.")
    st.stop()
teacher_id = teacher["id"]

courses = db.get_teacher_courses(teacher_id)
courses = [c for c in courses if c.get("is_active")]
course_options = {c["title"]: c["id"] for c in courses}

papers = db.get_exam_papers_for_teacher(teacher_id)
published_by_course = {
    p["course_id"]: p for p in papers if p["status"] == "published"
}

# -------------------------------------------------------------
# GENERATE A DRAFT
# -------------------------------------------------------------
st.markdown("### Generate a Final Exam draft")
st.caption(
    "One Gemini call per generation. The draft totals exactly 70 marks and "
    "covers the course syllabus; nothing is visible to students until you "
    "approve and publish it."
)
if not courses:
    st.info("You have no managed courses yet.")
else:
    gen_title = st.selectbox(
        "Course", list(course_options.keys()), key="exam_gen_course"
    )
    gen_course_id = course_options[gen_title]
    gen_course = next(c for c in courses if c["id"] == gen_course_id)
    existing = published_by_course.get(gen_course_id)
    if existing:
        st.caption(
            f"A published exam already exists for this course "
            f"(paper #{existing['id']}). Publishing a new draft will retire it."
        )
    if db._exam_gen_on_cooldown(gen_course_id, "paper"):
        st.warning(
            "Exam generation for this course is on cooldown after a recent "
            "failure. Please try again later or author questions manually."
        )
    else:
        if st.button("✨ Generate 70-mark draft", type="primary", key="exam_gen_btn"):
            with st.spinner("Generating exam questions with Gemini..."):
                try:
                    outline = db.get_course_outline(gen_course_id, teacher_id=teacher_id)
                except (PermissionError, sqlite3.Error) as err:
                    st.error(f"Could not load the course syllabus: {err}")
                    outline = None
                questions = gen_error = None
                if outline is not None:
                    questions, gen_error = exam_gen.generate_exam_questions(
                        course_title=gen_course["title"],
                        outline=outline,
                        difficulty=gen_course.get("level") or "Mixed",
                        fallback_syllabus=exam_gen.syllabus_fallback_text(
                            gen_course),
                    )
            if gen_error:
                db._record_exam_gen_failure(gen_course_id, "paper")
                st.error(
                    f"Generation failed ({gen_error}). No paper was saved — "
                    "you can try again later."
                )
            elif questions:
                # Resolve chapter/topic titles from the outline to ids.
                chapter_ids, topic_ids = {}, {}
                for ch in outline:
                    chapter_ids[str(ch.get("title") or "").strip().lower()] = ch["id"]
                    for t in ch.get("topics") or []:
                        topic_ids[str(t.get("title") or "").strip().lower()] = t["id"]
                for q in questions:
                    q["chapter_id"] = chapter_ids.get(
                        (q.get("chapter_title") or "").lower())
                    q["topic_id"] = topic_ids.get(
                        (q.get("topic_title") or "").lower())
                try:
                    paper_id = db.create_exam_paper_draft(
                        teacher_id=teacher_id,
                        course_id=gen_course_id,
                        title=f"Final Examination — {gen_course['title']}",
                        questions=questions,
                        generated_by="gemini",
                    )
                except (ValueError, sqlite3.Error, PermissionError) as err:
                    st.error(f"Could not save the draft: {err}")
                else:
                    db._clear_exam_gen_cooldown(gen_course_id, "paper")
                    st.success(
                        f"Draft exam #{paper_id} created with "
                        f"{len(questions)} questions (70 marks). Review it below."
                    )
                    st.rerun()

st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)

# -------------------------------------------------------------
# EXISTING PAPERS
# -------------------------------------------------------------
if not papers:
    st.info("No Final Exam papers yet. Generate a draft above.")
else:
    st.markdown("<b style='color:#0f172a;'>Your Final Exam papers</b>", unsafe_allow_html=True)
    status_badge = {
        "draft": ("DRAFT", "#fef3c7", "#92400e"),
        "approved": ("APPROVED", "#dbeafe", "#1e40af"),
        "published": ("PUBLISHED", "#dcfce7", "#166534"),
        "retired": ("RETIRED", "#f1f5f9", "#475569"),
    }
    for paper in papers:
        label, bg, fg = status_badge.get(paper["status"], (paper["status"].upper(), "#f1f5f9", "#475569"))
        badge = (
            f"<span style='background:{bg};color:{fg};padding:2px 10px;"
            f"border-radius:12px;font-size:0.75rem;font-weight:700;'>{label}</span>"
        )
        with st.expander(
            f"#{paper['id']} — {paper['course_title']} • {paper['title']} "
            f"({paper['total_marks']} marks, {paper['question_count']} questions) {badge}",
            expanded=paper["status"] == "draft",
        ):
            try:
                qs = db.get_exam_questions(paper["id"], teacher_id)
            except (PermissionError, sqlite3.Error) as err:
                st.error(str(err))
                continue
            st.caption(f"Total marks: {paper['total_marks']} / 70 required to publish.")

            for idx, q in enumerate(qs, 1):
                st.markdown(
                    f"**Q{idx}.** [{q['qtype'].upper()} — {q['marks']}m] "
                    f"{html.escape(q['prompt'])}"
                )
                if q.get("options"):
                    st.caption("Options: " + " | ".join(
                        html.escape(str(o)) for o in q["options"]))
                if q.get("answer_key"):
                    st.caption(f"Answer key: {html.escape(str(q['answer_key']))}")
                if q.get("model_answer"):
                    st.caption(f"Model answer: {html.escape(str(q['model_answer']))}")
                if q.get("marking_guide"):
                    st.caption(f"Marking guide: {html.escape(str(q['marking_guide']))}")
                c1, c2 = st.columns([3, 1])
                with c2:
                    if paper["status"] in ("draft", "approved"):
                        if st.button("Delete", key=f"exq_del_{q['id']}"):
                            try:
                                db.delete_exam_question(q["id"], teacher_id)
                                st.rerun()
                            except (PermissionError, sqlite3.Error) as err:
                                st.error(str(err))
                if paper["status"] in ("draft", "approved"):
                    with st.expander(f"Edit Q{idx}", expanded=False):
                        eq_prompt = st.text_area(
                            "Question text", value=q["prompt"], key=f"exq_p_{q['id']}"
                        )
                        eq_marks = st.number_input(
                            "Marks", 1, 70, int(q["marks"]), key=f"exq_m_{q['id']}"
                        )
                        eq_fields = {"prompt": eq_prompt, "marks": int(eq_marks)}
                        if q["qtype"] == "mcq":
                            eq_opts_text = st.text_area(
                                "Options (one per line)",
                                value="\n".join(q.get("options") or []),
                                key=f"exq_o_{q['id']}",
                            )
                            eq_fields["options"] = [
                                o.strip() for o in eq_opts_text.splitlines() if o.strip()
                            ]
                            eq_fields["answer_key"] = st.text_input(
                                "Correct option (A-D)", value=q.get("answer_key") or "",
                                key=f"exq_k_{q['id']}",
                            )
                        else:
                            eq_fields["model_answer"] = st.text_area(
                                "Model answer", value=q.get("model_answer") or "",
                                key=f"exq_a_{q['id']}",
                            )
                            eq_fields["marking_guide"] = st.text_area(
                                "Marking guide", value=q.get("marking_guide") or "",
                                key=f"exq_g_{q['id']}",
                            )
                        if st.button("Save changes", key=f"exq_save_{q['id']}"):
                            try:
                                db.update_exam_question(q["id"], teacher_id, **eq_fields)
                                st.success("Question updated.")
                                st.rerun()
                            except (ValueError, PermissionError, sqlite3.Error) as err:
                                st.error(str(err))
                st.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)

            # Manual question add
            if paper["status"] in ("draft", "approved"):
                with st.expander("Add a manual question", expanded=False):
                    mq_type = st.selectbox(
                        "Type", ["mcq", "short", "long"], key=f"exmq_type_{paper['id']}"
                    )
                    mq_prompt = st.text_area("Question", key=f"exmq_prompt_{paper['id']}")
                    mq_marks = st.number_input(
                        "Marks", 1, 70, 1, key=f"exmq_marks_{paper['id']}"
                    )
                    mq_opts = mq_key = mq_model = mq_guide = None
                    if mq_type == "mcq":
                        mq_opts_text = st.text_area(
                            "Options (one per line)", key=f"exmq_opts_{paper['id']}"
                        )
                        mq_opts = [o.strip() for o in mq_opts_text.splitlines() if o.strip()]
                        mq_key = st.text_input(
                            "Correct option (A/B/C/D or text)", key=f"exmq_key_{paper['id']}"
                        )
                    else:
                        mq_model = st.text_area("Model answer", key=f"exmq_model_{paper['id']}")
                        mq_guide = st.text_area(
                            "Marking guide", key=f"exmq_guide_{paper['id']}"
                        )
                    if st.button("Add question", key=f"exmq_add_{paper['id']}"):
                        try:
                            db.add_exam_question(paper["id"], teacher_id, {
                                "qtype": mq_type, "prompt": mq_prompt,
                                "options": mq_opts, "answer_key": mq_key,
                                "model_answer": mq_model, "marking_guide": mq_guide,
                                "marks": int(mq_marks),
                            })
                            st.success("Question added.")
                            st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as err:
                            st.error(str(err))

            # Status control
            st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
            sc1, sc2, sc3 = st.columns(3)
            with sc1:
                if paper["status"] == "draft":
                    if st.button("✅ Approve", type="primary", key=f"exp_ap_{paper['id']}"):
                        try:
                            db.set_exam_paper_status(paper["id"], teacher_id, "approved")
                            st.success("Exam approved — ready to publish.")
                            st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as err:
                            st.error(str(err))
                elif paper["status"] == "approved":
                    if st.button("✅ Publish to students", type="primary", key=f"exp_pub_{paper['id']}"):
                        try:
                            db.set_exam_paper_status(paper["id"], teacher_id, "published")
                            st.success("Exam published — enrolled students can now sit it.")
                            st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as err:
                            st.error(str(err))
                elif paper["status"] == "published":
                    st.caption("This is the live exam for the course.")
                else:
                    st.caption("Retired papers are kept for history only.")
            with sc2:
                if paper["status"] == "approved":
                    if st.button("↩️ Back to draft", key=f"exp_draft_{paper['id']}"):
                        try:
                            db.set_exam_paper_status(paper["id"], teacher_id, "draft")
                            st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as err:
                            st.error(str(err))
            with sc3:
                if paper["status"] in ("draft", "approved", "published"):
                    if st.button("🗄️ Retire", key=f"exp_ret_{paper['id']}"):
                        try:
                            db.set_exam_paper_status(paper["id"], teacher_id, "retired")
                            st.success("Paper retired.")
                            st.rerun()
                        except (ValueError, PermissionError, sqlite3.Error) as err:
                            st.error(str(err))
