import json
import sqlite3
import time
from datetime import datetime
from html import escape as _html_escape

import pandas as pd
import plotly.express as px
import streamlit as st

from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.formatting import fmt_marks
import database.data as db


st.set_page_config(
    page_title="LearnAI Admin Portal",
    page_icon="🛡️",
    layout="wide",
)
apply_custom_theme()
render_sidebar_header()

admin_session = st.session_state.get("admin_session")
if not db.is_admin_session_valid(admin_session):
    st.session_state.pop("admin_session", None)
    st.session_state.pop("admin_last_activity", None)
    st.error("Your administrator session is invalid or has expired. Sign in again.")
    st.stop()

now = int(time.time())
last_activity = st.session_state.get("admin_last_activity", admin_session["issued_at"])
if type(last_activity) is not int or now - last_activity >= 30 * 60:
    st.session_state.pop("admin_session", None)
    st.session_state.pop("admin_last_activity", None)
    st.error("Your administrator session expired due to inactivity. Sign in again.")
    st.stop()
st.session_state["admin_last_activity"] = now

heading, logout_column = st.columns([4, 1])
with heading:
    st.markdown("""
    <div class="hero-container">
        <h2>LearnAI Administration</h2>
        <p>Manage courses, access, people, enrollments, and learning outcomes.</p>
    </div>
    """, unsafe_allow_html=True)
with logout_column:
    if st.button("Sign out", use_container_width=True):
        st.session_state["_auth_bridge_clear"] = True
        st.session_state.pop("auth_token", None)
        db.logout_admin(st.session_state)
        st.rerun()

section = st.radio(
    "Admin section",
    [
        "Dashboard",
        "Activity & Notifications",
        "Manage Teachers",
        "Manage Students",
        "Manage All Courses",
        "Course Access",
        "Enrollments & Progress",
        "Submissions & Certificates",
        "Final Examinations",
        "Reports & Analytics",
        "User Management",
    ],
    horizontal=True,
    key="admin_section",
)


def _load_admin_data(loader):
    try:
        return loader(admin_session)
    except (PermissionError, sqlite3.Error) as error:
        st.error(f"Unable to load administrator data: {error}")
        st.stop()


if section == "Dashboard":
    dashboard = _load_admin_data(db.get_admin_dashboard)
elif section == "Activity & Notifications":
    pass
elif section == "Manage Teachers":
    teachers = _load_admin_data(db.get_admin_teachers)
elif section == "Manage Students":
    students = _load_admin_data(db.get_admin_students)
elif section == "Manage All Courses":
    courses = _load_admin_data(db.get_admin_courses)
elif section == "Course Access":
    teachers = _load_admin_data(db.get_admin_teachers)
    courses = _load_admin_data(db.get_admin_courses)
elif section == "Enrollments & Progress":
    pass
elif section == "Submissions & Certificates":
    assignments = _load_admin_data(db.get_admin_assignments)
elif section == "Reports & Analytics":
    assignments = _load_admin_data(db.get_admin_assignments)
elif section == "User Management":
    students = _load_admin_data(db.get_admin_students)
    teachers = _load_admin_data(db.get_admin_teachers)

if section == "Activity & Notifications":
    unread_admin = db.get_unread_admin_notification_count()
    feed_left, feed_right = st.columns([5, 1])
    with feed_left:
        feed_badge = f" ` {unread_admin} new`" if unread_admin else ""
        st.markdown(f"📋 **Platform Activity**{feed_badge}")
        st.caption(
            "Read-only feed of registrations, submissions, grading, "
            "publishing, and achievements across the platform."
        )
    with feed_right:
        if unread_admin:
            if st.button("Mark all read", key="admin_notif_mark_all",
                         type="secondary", use_container_width=True):
                db.mark_all_admin_notifications_read()
                st.rerun()
    activity = db.get_admin_notifications(limit=100)
    if not activity:
        st.info("No platform activity recorded yet.")
    else:
        for entry in activity:
            is_unread = not entry["is_read"]
            actor = entry["actor_name"] or entry["actor_type"] or "system"
            with st.container(border=True):
                title_md = f"**{_html_escape(entry['title'])}**"
                if is_unread:
                    title_md += "  ` NEW`"
                st.markdown(title_md)
                st.markdown(
                    f"<div style='font-size:0.85rem;color:#475569;line-height:1.45;'>{_html_escape(entry['message'])}</div>",
                    unsafe_allow_html=True,
                )
                st.caption(
                    f"{str(entry['created_at'])[:16].replace('T', ' ')} · "
                    f"{entry['actor_type'] or 'system'}: {actor} · "
                    f"{entry['type']}"
                )
                if is_unread:
                    if st.button("Mark as read", key=f"admin_notif_{entry['id']}",
                                 use_container_width=True):
                        db.mark_admin_notification_read(entry["id"])
                        st.rerun()
            st.markdown("<div style='height:6px;'></div>", unsafe_allow_html=True)

if section == "Dashboard":
    st.markdown(
        """
        <div style="padding: 0 0 20px 0;">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:18px;">
                <div>
                    <h3 style="margin:0; color:#0f172a; font-weight:800;">Executive overview</h3>
                    <p style="margin:6px 0 0 0; color:#475569; font-size:0.92rem;">Platform health, learner activity, and teaching coverage at a glance.</p>
                </div>
                <div style="background:#eef2ff; color:#4338ca; border:1px solid #c7d2fe; border-radius:999px; padding:8px 14px; font-size:0.8rem; font-weight:700;">
                    Updated live
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    metrics = st.columns(5)
    metric_values = (
        ("Students", dashboard["students"], "#4f46e5", "Active learners"),
        ("Teachers", dashboard["teachers"], "#0ea5e9", "Faculty accounts"),
        ("Courses", dashboard["courses"], "#10b981", "Published tracks"),
        ("Assignments", dashboard["assignments"], "#f59e0b", "Open tasks"),
        ("Overall progress", f"{dashboard['overall_progress_pct']}%", "#8b5cf6", "Avg. progress"),
    )
    for column, (label, value, color, subtitle) in zip(metrics, metric_values):
        with column:
            st.markdown(
                f"""
                <div style="background:#ffffff; border:1px solid #e2e8f0; border-radius:16px; box-shadow:0 4px 12px rgba(15,23,42,0.04); padding:18px 18px 16px; min-height:128px;">
                    <div style="font-size:0.76rem; font-weight:700; color:#64748b; letter-spacing:0.06em; text-transform:uppercase; margin-bottom:12px;">{label}</div>
                    <div style="font-size:2rem; font-weight:800; color:{color}; margin-bottom:8px;">{value}</div>
                    <div style="font-size:0.8rem; color:#475569;">{subtitle}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
    st.caption(
        "Overall progress is the average stored completion percentage across "
        "all student-course enrollments."
    )

if section == "Manage Teachers":
    st.subheader("Teacher accounts")
    if teachers:
        st.dataframe(
            [{
                "ID": item["id"],
                "Name": item["name"],
                "Email": item["email"],
                "Department": item["department"],
                "Specialization": item["specialization"],
                "Programs": ", ".join(item["program_permissions"]),
                "Course grants": len(item["course_permissions"]),
                "Created": item["created_at"],
            } for item in teachers],
            use_container_width=True,
            hide_index=True,
        )
        teacher_by_id = {item["id"]: item for item in teachers}
        selected_teacher_id = st.selectbox(
            "Select a teacher to manage",
            list(teacher_by_id),
            format_func=lambda value: (
                f"{teacher_by_id[value]['name']} · {teacher_by_id[value]['email']}"
            ),
            key="admin_teacher_id",
        )
        selected_teacher = teacher_by_id[selected_teacher_id]

        with st.form("admin_teacher_profile_form"):
            teacher_name = st.text_input("Name", value=selected_teacher["name"])
            teacher_email = st.text_input("Email", value=selected_teacher["email"])
            teacher_department = st.text_input(
                "Department", value=selected_teacher["department"] or ""
            )
            teacher_profession = st.text_input(
                "Profession", value=selected_teacher["profession"] or ""
            )
            teacher_specialization = st.text_input(
                "Specialization", value=selected_teacher["specialization"] or ""
            )
            current_experience = selected_teacher["experience_years"]
            has_experience = st.checkbox(
                "Experience is known",
                value=current_experience is not None,
            )
            experience_value = st.number_input(
                "Experience (years)",
                min_value=0,
                max_value=60,
                value=int(current_experience or 0),
                disabled=not has_experience,
            )
            save_teacher = st.form_submit_button("Save teacher profile")
        if save_teacher:
            try:
                db.update_admin_teacher_profile(
                    admin_session,
                    selected_teacher_id,
                    teacher_name,
                    teacher_email,
                    teacher_department,
                    teacher_profession,
                    teacher_specialization,
                    int(experience_value) if has_experience else None,
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Teacher profile updated.")
                st.rerun()

        with st.form("admin_program_permissions_form"):
            selected_programs = st.multiselect(
                "Academic programs this teacher may manage",
                list(db.ACADEMIC_PROGRAMS),
                default=selected_teacher["program_permissions"],
            )
            save_programs = st.form_submit_button("Save program permissions")
        if save_programs:
            try:
                db.set_teacher_program_permissions(
                    admin_session, selected_teacher_id, selected_programs
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Teacher program permissions updated.")
                st.rerun()
    else:
        st.info("No teacher accounts exist yet.")

if section == "Manage Students":
    st.subheader("Student accounts")
    if students:
        st.dataframe(
            [{
                "ID": item["id"],
                "Name": item["name"],
                "Email": item["email"],
                "Learner category": item["learner_category"] or "Not completed",
                "Program": item["program_code"] or "",
                "Academic year": item["academic_year"] or "",
                "Semester/year": item["semester_or_year"] or "",
                "Enrollments": item["enrollment_count"],
                "Average progress": f"{item['average_progress_pct']}%",
            } for item in students],
            use_container_width=True,
            hide_index=True,
        )
        student_by_id = {item["id"]: item for item in students}
        selected_student_id = st.selectbox(
            "Select a student to manage",
            list(student_by_id),
            format_func=lambda value: (
                f"{student_by_id[value]['name']} · {student_by_id[value]['email']}"
            ),
            key="admin_student_id",
        )
        selected_student = student_by_id[selected_student_id]
        with st.form("admin_student_profile_form"):
            student_name = st.text_input("Name", value=selected_student["name"])
            student_goal = st.text_input("Learning goal", value=selected_student["goal"] or "")
            student_skill = st.text_input(
                "Skill level", value=selected_student["skill_level"] or ""
            )
            save_student = st.form_submit_button("Save student profile")
        if save_student:
            try:
                db.update_admin_student_profile(
                    admin_session,
                    selected_student_id,
                    student_name,
                    student_goal,
                    student_skill,
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Student profile updated.")
                st.rerun()

        selected_category = st.selectbox(
            "Academic profile action",
            ["No change", *db.LEARNER_CATEGORIES],
            format_func=lambda value: (
                "No change"
                if value == "No change"
                else value.replace("_", " ").title()
            ),
            key="admin_student_category",
        )
        if selected_category != "No change":
            if selected_category == "external_learner":
                selected_program = "Select program..."
                academic_year = ""
                semester_or_year = ""
                st.info(
                    "External learners do not need an academic degree, year, or semester."
                )
            else:
                profile_col1, profile_col2 = st.columns(2)
                program_options = ["Select program...", *db.ACADEMIC_PROGRAMS]
                current_program = selected_student["program_code"]
                program_index = (
                    program_options.index(current_program)
                    if current_program in program_options
                    else 0
                )
                with profile_col1:
                    selected_program = st.selectbox(
                        "Academic program",
                        program_options,
                        index=program_index,
                        key="admin_student_program",
                    )
                    academic_year = st.text_input(
                        "Academic year",
                        value=selected_student["academic_year"] or "",
                        key="admin_student_year",
                    )
                with profile_col2:
                    semester_or_year = st.text_input(
                        "Semester/year",
                        value=selected_student["semester_or_year"] or "",
                        key="admin_student_semester",
                    )
            if st.button("Save academic profile", key="admin_save_student_academics"):
                program_value = (
                    None if selected_program == "Select program..." else selected_program
                )
                try:
                    db.update_admin_student_academic_profile(
                        admin_session,
                        selected_student_id,
                        selected_category,
                        program_value,
                        academic_year,
                        semester_or_year,
                    )
                except (ValueError, PermissionError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.session_state["acad_profile_flash"] = (
                        "Academic profile saved successfully."
                    )
                    st.rerun()
            acad_flash = st.session_state.pop("acad_profile_flash", None)
            if acad_flash:
                st.success(acad_flash)
    else:
        st.info("No student accounts exist yet.")

if section == "Manage All Courses":
    st.subheader("Create an administrator-managed course")
    with st.form("admin_create_course_form"):
        new_title = st.text_input("Course title")
        new_description = st.text_area("Description")
        new_type = st.selectbox("Course type", ["academic", "skill"])
        first_col, second_col = st.columns(2)
        with first_col:
            new_category = st.text_input("Category")
            new_level = st.text_input("Level", value="Beginner")
            new_duration = st.text_input("Duration", value="Self-paced")
        with second_col:
            if new_type == "academic":
                new_program = st.selectbox("Program", list(db.ACADEMIC_PROGRAMS))
                new_year = st.text_input("Academic year")
                new_semester = st.text_input("Semester/year")
                new_skill_track = None
            else:
                new_program = new_year = new_semester = None
                new_skill_track = st.text_input("Skill track")
            new_objectives = st.text_area("Learning objectives")
        create_course = st.form_submit_button("Create draft course", type="primary")
    if create_course:
        try:
            new_course_id = db.create_admin_course(
                admin_session,
                new_title,
                new_description,
                new_type,
                category=new_category,
                level=new_level,
                duration=new_duration,
                program_code=new_program,
                academic_year=new_year,
                semester_or_year=new_semester,
                skill_track=new_skill_track,
                learning_objectives=new_objectives,
                modules=[],
            )
        except (ValueError, PermissionError, sqlite3.Error) as error:
            st.error(str(error))
        else:
            st.success(f"Draft course #{new_course_id} created.")
            st.rerun()

    st.divider()
    st.subheader("All courses")
    if courses:
        st.dataframe(
            [{
                "ID": item["id"],
                "Title": item["title"],
                "Type": item["course_type"],
                "Program": item["program_code"] or item["skill_track"] or "",
                "Owner": item["teacher_name"] or "Administrator / legacy",
                "Active": item["is_active"],
                "Publication": item["publication_status"],
            } for item in courses],
            use_container_width=True,
            hide_index=True,
        )
        course_by_id = {item["id"]: item for item in courses}
        selected_course_id = st.selectbox(
            "Select a course to manage",
            list(course_by_id),
            format_func=lambda value: (
                f"#{value} · {course_by_id[value]['title']} "
                f"({course_by_id[value]['course_type']})"
            ),
            key="admin_course_id",
        )
        selected_course = course_by_id[selected_course_id]
        with st.form(f"admin_edit_course_{selected_course_id}"):
            edited_title = st.text_input("Title", value=selected_course["title"])
            edited_description = st.text_area(
                "Description", value=selected_course["description"]
            )
            edited_category = st.text_input(
                "Category", value=selected_course["category"]
            )
            edit_col1, edit_col2 = st.columns(2)
            with edit_col1:
                edited_level = st.text_input("Level", value=selected_course["level"])
            with edit_col2:
                edited_duration = st.text_input(
                    "Duration", value=selected_course["duration"]
                )
            edited_icon = st.text_input("Icon", value=selected_course["icon"] or "📚")
            edited_objectives = st.text_area(
                "Learning objectives",
                value=selected_course["learning_objectives"] or "",
            )
            edited_modules_json = st.text_area(
                "Module content (JSON)",
                value=json.dumps(selected_course["modules"], ensure_ascii=False, indent=2),
                height=180,
                help="Use a JSON array of modules with unique positive integer IDs and titles.",
            )
            edited_completion = st.number_input(
                "Completion criterion (%)",
                min_value=1,
                max_value=100,
                value=int(selected_course["completion_pct_required"]),
            )
            edited_quiz = st.number_input(
                "Quiz passing criterion (%)",
                min_value=0,
                max_value=100,
                value=int(selected_course["quiz_pass_pct_required"]),
            )
            save_course = st.form_submit_button("Save course")
        if save_course:
            try:
                parsed_modules = json.loads(edited_modules_json)
                if not isinstance(parsed_modules, list):
                    raise ValueError("Module content must be a JSON array.")
                db.update_admin_course(
                    admin_session,
                    selected_course_id,
                    edited_title,
                    edited_description,
                    edited_category,
                    edited_level,
                    edited_duration,
                    edited_icon,
                    parsed_modules,
                    edited_objectives,
                    int(edited_completion),
                    int(edited_quiz),
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Course updated.")
                st.rerun()

        st.markdown('<div id="admin-actions-marker"></div>', unsafe_allow_html=True)
        action_col1, action_col2, action_col3 = st.columns(3)
        with action_col1:
            if selected_course["publication_status"] == "published":
                if st.button("Unpublish course", key=f"admin_unpublish_{selected_course_id}"):
                    try:
                        db.set_admin_course_publication(
                            admin_session, selected_course_id, False
                        )
                    except (ValueError, PermissionError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.success("Course unpublished.")
                        st.rerun()
            elif st.button("Publish course", key=f"admin_publish_{selected_course_id}"):
                try:
                    db.set_admin_course_publication(
                        admin_session, selected_course_id, True
                    )
                except (ValueError, PermissionError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.success("Course published.")
                    st.rerun()
        with action_col2:
            active_label = "Archive course" if selected_course["is_active"] else "Restore course"
            if st.button(active_label, key=f"admin_active_{selected_course_id}"):
                try:
                    db.set_admin_course_active(
                        admin_session,
                        selected_course_id,
                        not selected_course["is_active"],
                    )
                except (ValueError, PermissionError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.success("Course availability updated.")
                    st.rerun()
        with action_col3:
            if st.button(
                "Delete unused course",
                key=f"admin_delete_{selected_course_id}",
                type="secondary",
            ):
                try:
                    db.delete_admin_course(admin_session, selected_course_id)
                except (ValueError, PermissionError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.success("Unused course deleted.")
                    st.rerun()

        st.divider()
        st.subheader("Chapters, topics, resources, and quizzes")
        if selected_course["course_type"] == "legacy":
            st.info(
                "Legacy modules and lesson resources remain available. Published, active "
                "chapters and topics added here also appear in the enrolled students' "
                "course view."
            )

        with st.form(f"admin_create_chapter_{selected_course_id}"):
            chapter_title = st.text_input("New chapter title")
            chapter_description = st.text_area("Chapter description")
            chapter_objectives = st.text_area("Chapter learning objectives")
            create_chapter = st.form_submit_button("Add chapter")
        if create_chapter:
            try:
                db.create_admin_course_chapter(
                    admin_session,
                    selected_course_id,
                    chapter_title,
                    chapter_description,
                    chapter_objectives,
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Chapter added.")
                st.rerun()

        try:
            admin_outline = db.get_admin_course_outline(
                admin_session, selected_course_id
            )
        except (ValueError, PermissionError, sqlite3.Error) as error:
            st.error(f"Unable to load course content: {error}")
            admin_outline = []

        for chapter in admin_outline:
            with st.expander(
                f"{'Chapter' if chapter['is_active'] else 'Archived chapter'} · {chapter['title']}",
                expanded=False,
            ):
                with st.form(f"admin_edit_chapter_{chapter['id']}"):
                    edited_chapter_title = st.text_input(
                        "Chapter title", value=chapter["title"]
                    )
                    edited_chapter_description = st.text_area(
                        "Chapter description", value=chapter["description"]
                    )
                    edited_chapter_objectives = st.text_area(
                        "Chapter objectives", value=chapter["learning_objectives"]
                    )
                    save_chapter = st.form_submit_button("Save chapter")
                if save_chapter:
                    try:
                        db.update_admin_course_chapter(
                            admin_session,
                            chapter["id"],
                            edited_chapter_title,
                            edited_chapter_description,
                            edited_chapter_objectives,
                        )
                    except (ValueError, PermissionError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.success("Chapter updated.")
                        st.rerun()
                if chapter["is_active"] and st.button(
                    "Archive chapter and its topics",
                    key=f"admin_archive_chapter_{chapter['id']}",
                ):
                    try:
                        db.archive_admin_course_chapter(admin_session, chapter["id"])
                    except (ValueError, PermissionError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.success("Chapter and topics archived; learning history was retained.")
                        st.rerun()
                elif not chapter["is_active"] and st.button(
                    "Restore chapter",
                    key=f"admin_restore_chapter_{chapter['id']}",
                ):
                    try:
                        db.set_admin_course_chapter_active(
                            admin_session, chapter["id"], True
                        )
                    except (ValueError, PermissionError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.success("Chapter restored. Restore its topics individually as needed.")
                        st.rerun()

                if chapter["is_active"]:
                    with st.form(f"admin_create_topic_{chapter['id']}"):
                        topic_title = st.text_input("New topic title")
                        topic_description = st.text_area("Topic description")
                        topic_objectives = st.text_area("Topic learning objectives")
                        topic_notes = st.text_area("Study notes")
                        topic_concepts = st.text_area("Important concepts")
                        create_topic = st.form_submit_button("Add topic")
                    if create_topic:
                        try:
                            db.create_admin_course_topic(
                                admin_session,
                                chapter["id"],
                                topic_title,
                                topic_description,
                                topic_objectives,
                                topic_notes,
                                topic_concepts,
                            )
                        except (ValueError, PermissionError, sqlite3.Error) as error:
                            st.error(str(error))
                        else:
                            st.success("Topic added.")
                            st.rerun()

                for topic in chapter["topics"]:
                    with st.expander(
                        f"{'Topic' if topic['is_active'] else 'Archived topic'} · {topic['title']}",
                        expanded=False,
                    ):
                        with st.form(f"admin_edit_topic_{topic['id']}"):
                            edited_topic_title = st.text_input(
                                "Topic title", value=topic["title"]
                            )
                            edited_topic_description = st.text_area(
                                "Topic description", value=topic["description"]
                            )
                            edited_topic_objectives = st.text_area(
                                "Topic objectives", value=topic["learning_objectives"]
                            )
                            edited_topic_notes = st.text_area(
                                "Study notes", value=topic["notes"]
                            )
                            edited_topic_concepts = st.text_area(
                                "Important concepts", value=topic["important_concepts"]
                            )
                            save_topic = st.form_submit_button("Save topic")
                        if save_topic:
                            try:
                                db.update_admin_course_topic(
                                    admin_session,
                                    topic["id"],
                                    edited_topic_title,
                                    edited_topic_description,
                                    edited_topic_objectives,
                                    edited_topic_notes,
                                    edited_topic_concepts,
                                )
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Topic updated.")
                                st.rerun()
                        if topic["is_active"] and st.button(
                            "Archive topic",
                            key=f"admin_archive_topic_{topic['id']}",
                        ):
                            try:
                                db.archive_admin_course_topic(admin_session, topic["id"])
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Topic archived; progress and quiz history were retained.")
                                st.rerun()
                        elif not topic["is_active"] and chapter["is_active"] and st.button(
                            "Restore topic",
                            key=f"admin_restore_topic_{topic['id']}",
                        ):
                            try:
                                db.set_admin_course_topic_active(
                                    admin_session, topic["id"], True
                                )
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Topic restored.")
                                st.rerun()

                        if topic["resources"]:
                            st.dataframe(
                                [{
                                    "Type": item["type"],
                                    "Title": item["title"],
                                    "URL": item["url"] or "",
                                    "File": item["filename"] or "",
                                } for item in topic["resources"]],
                                use_container_width=True,
                                hide_index=True,
                            )
                            resource_ids = {
                                item["id"]: item for item in topic["resources"]
                            }
                            selected_resource_id = st.selectbox(
                                "Resource to edit or remove",
                                list(resource_ids),
                                format_func=lambda value: resource_ids[value]["title"],
                                key=f"admin_resource_select_{topic['id']}",
                            )
                            selected_resource = resource_ids[selected_resource_id]
                            with st.form(f"admin_edit_resource_{selected_resource_id}"):
                                edited_resource_title = st.text_input(
                                    "Resource title",
                                    value=selected_resource["title"],
                                )
                                edited_resource_category = st.selectbox(
                                    "Resource category",
                                    ["Notes", "Videos", "Examples", "Exercises"],
                                    index=["Notes", "Videos", "Examples", "Exercises"].index(
                                        (selected_resource.get("category") or "Notes").capitalize()
                                    ) if selected_resource.get("category") else 0,
                                    key=f"admin_resource_category_{selected_resource_id}",
                                )
                                edited_resource_url = (
                                    st.text_input(
                                        "HTTPS URL",
                                        value=selected_resource["url"] or "",
                                    )
                                    if selected_resource["type"] in {"link", "video"}
                                    else None
                                )
                                replacement_upload = None
                                replacement_reading = None
                                if selected_resource["type"] == "document":
                                    replacement_upload = st.file_uploader(
                                        "Replace document (optional)",
                                        type=["pdf", "txt"],
                                        key=f"admin_replace_resource_{selected_resource_id}",
                                    )
                                elif selected_resource["type"] == "reading":
                                    replacement_reading = st.text_area(
                                        "Reading content",
                                        value=selected_resource["content_text"],
                                    )
                                save_resource = st.form_submit_button("Save resource details")
                            if save_resource:
                                replacement_content = None
                                replacement_filename = None
                                replacement_mime_type = None
                                if replacement_upload:
                                    replacement_content = replacement_upload.getvalue()
                                    replacement_filename = replacement_upload.name
                                    replacement_mime_type = replacement_upload.type
                                elif replacement_reading is not None:
                                    replacement_content = replacement_reading.encode("utf-8")
                                try:
                                    db.update_admin_topic_resource(
                                        admin_session,
                                        selected_resource_id,
                                        edited_resource_title,
                                        edited_resource_url,
                                        replacement_filename,
                                        replacement_mime_type,
                                        replacement_content,
                                        edited_resource_category.lower(),
                                    )
                                except (ValueError, PermissionError, sqlite3.Error) as error:
                                    st.error(str(error))
                                else:
                                    st.success("Resource updated.")
                                    st.rerun()
                            if st.button(
                                "Remove resource",
                                key=f"admin_resource_remove_{topic['id']}",
                            ):
                                try:
                                    db.delete_admin_topic_resource(
                                        admin_session, selected_resource_id
                                    )
                                except (ValueError, PermissionError, sqlite3.Error) as error:
                                    st.error(str(error))
                                else:
                                    st.success("Resource removed.")
                                    st.rerun()

                        with st.form(f"admin_add_resource_{topic['id']}"):
                            resource_type = st.selectbox(
                                "Resource type",
                                ["link", "video", "document", "reading"],
                                key=f"admin_resource_type_{topic['id']}",
                            )
                            resource_category = st.selectbox(
                                "Resource category",
                                ["Notes", "Videos", "Examples", "Exercises"],
                                key=f"admin_resource_category_add_{topic['id']}",
                            )
                            resource_title = st.text_input("Resource title")
                            resource_url = ""
                            resource_upload = None
                            resource_text = ""
                            if resource_type in {"link", "video"}:
                                resource_url = st.text_input("HTTPS URL")
                            elif resource_type == "document":
                                resource_upload = st.file_uploader(
                                    "PDF or plain-text document",
                                    type=["pdf", "txt"],
                                    key=f"admin_resource_upload_{topic['id']}",
                                )
                            else:
                                resource_text = st.text_area("Reading content")
                            add_resource = st.form_submit_button("Add learning resource")
                        if add_resource:
                            upload_content = None
                            filename = None
                            mime_type = None
                            if resource_type == "reading":
                                upload_content = resource_text.encode("utf-8")
                                filename = f"{resource_title.strip() or 'reading'}.txt"
                                mime_type = "text/plain"
                            elif resource_upload:
                                upload_content = resource_upload.getvalue()
                                filename = resource_upload.name
                                mime_type = resource_upload.type
                            try:
                                db.save_admin_topic_resource(
                                    admin_session,
                                    topic["id"],
                                    resource_type,
                                    resource_title,
                                    resource_url,
                                    filename,
                                    mime_type,
                                    upload_content,
                                    resource_category.lower(),
                                )
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Learning resource added.")
                                st.rerun()

                        quiz = topic["quiz"]
                        if quiz:
                            st.caption(
                                f"Quiz attempts: {quiz['attempt_count']} · "
                                f"Status: {'active' if quiz['is_active'] else 'inactive'}"
                            )
                            if quiz["attempt_count"]:
                                st.info(
                                    "Question editing is locked because students have "
                                    "attempted this quiz. Quiz metadata can still be "
                                    "updated without changing question history."
                                )
                            questions_for_editor = [{
                                "prompt": item["prompt"],
                                "options": item["options"],
                                "correct_answer": item["correct_answer"],
                                "explanation": item["explanation"],
                                "marks": item["marks"],
                            } for item in quiz["questions"]]
                        else:
                            questions_for_editor = [{
                                "prompt": "",
                                "options": [
                                    {"id": "A", "text": ""},
                                    {"id": "B", "text": ""},
                                ],
                                "correct_answer": "A",
                                "explanation": "",
                                "marks": 1,
                            }]
                        with st.form(f"admin_save_quiz_{topic['id']}"):
                            quiz_title = st.text_input(
                                "Quiz title",
                                value=quiz["title"] if quiz else "",
                            )
                            quiz_passing = st.number_input(
                                "Passing percentage",
                                min_value=0,
                                max_value=100,
                                value=quiz["passing_pct"] if quiz else 70,
                            )
                            quiz_time_limit = st.number_input(
                                "Time limit in minutes (0 = none)",
                                min_value=0,
                                value=quiz["time_limit_minutes"] or 0 if quiz else 0,
                            )
                            quiz_json = st.text_area(
                                "Questions (JSON)",
                                value=json.dumps(
                                    questions_for_editor,
                                    ensure_ascii=False,
                                    indent=2,
                                ),
                                height=220,
                                disabled=bool(quiz and quiz["attempt_count"]),
                            )
                            save_quiz = st.form_submit_button("Save quiz")
                        if save_quiz:
                            try:
                                parsed_questions = json.loads(quiz_json)
                                if not isinstance(parsed_questions, list):
                                    raise ValueError("Quiz questions must be a JSON array.")
                                db.save_admin_topic_quiz(
                                    admin_session,
                                    topic["id"],
                                    quiz_title,
                                    parsed_questions,
                                    int(quiz_passing),
                                    int(quiz_time_limit) or None,
                                )
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Quiz saved.")
                                st.rerun()
                        if quiz:
                            if st.button(
                                "Deactivate quiz" if quiz["is_active"] else "Activate quiz",
                                key=f"admin_quiz_active_{topic['id']}",
                            ):
                                try:
                                    db.set_admin_topic_quiz_active(
                                        admin_session, topic["id"], not quiz["is_active"]
                                    )
                                except (ValueError, PermissionError, sqlite3.Error) as error:
                                    st.error(str(error))
                                else:
                                    st.success("Quiz status updated.")
                                    st.rerun()
        if selected_course["course_type"] == "legacy":
            st.divider()
            st.subheader("Legacy module lesson resources")
            try:
                legacy_resources = db.get_admin_legacy_lesson_resources(
                    admin_session, selected_course_id
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(f"Unable to load legacy lesson resources: {error}")
            else:
                for resource in legacy_resources:
                    module = next(
                        (
                            item for item in selected_course["modules"]
                            if item["id"] == resource["module_id"]
                        ),
                        {"title": f"Module {resource['module_id']}"},
                    )
                    with st.expander(
                        f"Module {resource['module_id']} · {module['title']}",
                        expanded=False,
                    ):
                        with st.form(
                            f"admin_legacy_resource_{selected_course_id}_{resource['module_id']}"
                        ):
                            legacy_objectives = st.text_area(
                                "Learning objectives",
                                value=resource["learning_objectives"],
                            )
                            legacy_notes = st.text_area(
                                "Lesson notes", value=resource["notes"]
                            )
                            legacy_video_title = st.text_input(
                                "Video title", value=resource["video_title"]
                            )
                            legacy_video_url = st.text_input(
                                "HTTPS video URL", value=resource["video_url"]
                            )
                            legacy_provider = st.text_input(
                                "Video provider", value=resource["video_provider"]
                            )
                            legacy_verified = st.checkbox(
                                "Video URL verified",
                                value=resource["video_verified"],
                            )
                            save_legacy_resource = st.form_submit_button(
                                "Save lesson resource"
                            )
                        if save_legacy_resource:
                            try:
                                db.update_admin_legacy_lesson_resource(
                                    admin_session,
                                    selected_course_id,
                                    resource["module_id"],
                                    legacy_objectives,
                                    legacy_notes,
                                    legacy_video_title,
                                    legacy_video_url,
                                    legacy_provider,
                                    legacy_verified,
                                )
                            except (ValueError, PermissionError, sqlite3.Error) as error:
                                st.error(str(error))
                            else:
                                st.success("Legacy lesson resource saved.")
                                st.rerun()
    else:
        st.info("No courses are available.")

if section == "Course Access":
    st.subheader("Assign or revoke course-specific teacher access")
    if not teachers or not courses:
        st.info("Create or register at least one teacher and course first.")
    else:
        teacher_options = {item["id"]: item for item in teachers}
        course_options = {item["id"]: item for item in courses}
        with st.form("admin_grant_course_access_form"):
            grant_teacher_id = st.selectbox(
                "Teacher",
                list(teacher_options),
                format_func=lambda value: (
                    f"{teacher_options[value]['name']} · {teacher_options[value]['email']}"
                ),
            )
            grant_course_id = st.selectbox(
                "Course",
                list(course_options),
                format_func=lambda value: (
                    f"#{value} · {course_options[value]['title']}"
                ),
            )
            grant_access = st.form_submit_button("Grant course access", type="primary")
        if grant_access:
            try:
                db.grant_teacher_course_access(
                    admin_session, grant_teacher_id, grant_course_id
                )
            except (ValueError, PermissionError, sqlite3.Error) as error:
                st.error(str(error))
            else:
                st.success("Teacher course access granted.")
                st.rerun()

        grants = db.get_admin_course_access(admin_session)
        if grants:
            st.dataframe(
                [{
                    "Teacher": item["teacher_name"],
                    "Course": item["course_title"],
                    "Type": item["course_type"],
                    "Granted": item["granted_at"],
                } for item in grants],
                use_container_width=True,
                hide_index=True,
            )
            grant_options = {
                (item["teacher_id"], item["course_id"]): item for item in grants
            }
            selected_grant = st.selectbox(
                "Select a permission to revoke",
                list(grant_options),
                format_func=lambda value: (
                    f"{grant_options[value]['teacher_name']} · "
                    f"{grant_options[value]['course_title']}"
                ),
            )
            if st.button("Revoke selected access"):
                try:
                    db.revoke_teacher_course_access(
                        admin_session, selected_grant[0], selected_grant[1]
                    )
                except (ValueError, PermissionError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.success("Course access revoked.")
                    st.rerun()
        else:
            st.info("No course-specific access grants exist.")

if section == "Enrollments & Progress":
    st.subheader("Student enrollments and stored progress")
    enrollments = db.get_admin_enrollments(admin_session)
    if enrollments:
        st.dataframe(
            [{
                "Student": item["student_name"],
                "Email": item["student_email"],
                "Course": item["course_title"],
                "Progress": f"{item['progress_pct']}%",
                "Completed modules": ", ".join(
                    str(value) for value in item["completed_modules"]
                ),
                "Enrolled": item["enrolled_at"],
                "Last accessed": item["last_accessed"],
            } for item in enrollments],
            use_container_width=True,
            hide_index=True,
        )
        from utils.admin_enrollments_pdf import build_enrollments_report_pdf
        st.download_button(
            "⬇️ Download Enrollments & Progress Report (PDF)",
            data=build_enrollments_report_pdf(enrollments),
            file_name=f"LearnAI_Enrollments_Progress_{datetime.now().strftime('%Y%m%d')}.pdf",
            mime="application/pdf",
            type="secondary",
        )
    else:
        st.info("No student enrollments have been recorded.")

if section == "Submissions & Certificates":
    st.subheader("Assignment submissions")
    if assignments:
        assignment_by_id = {item["id"]: item for item in assignments}
        selected_assignment_id = st.selectbox(
            "Assignment",
            list(assignment_by_id),
            format_func=lambda value: (
                f"{assignment_by_id[value]['title']} · "
                f"{assignment_by_id[value]['course_title'] or 'Course unavailable'}"
            ),
            key="admin_submission_assignment",
        )
        try:
            submissions = db.get_admin_assignment_submissions(
                admin_session, selected_assignment_id
            )
        except (PermissionError, sqlite3.Error) as error:
            st.error(f"Unable to load assignment submissions: {error}")
        else:
            if submissions:
                st.dataframe(
                    [{
                        "Student": item["student_name"],
                        "Email": item["student_email"],
                        "Status": item["status"],
                        "Score XP": item["score_xp"],
                        "Submitted": item["submitted_at"],
                        "Graded": item["graded_at"],
                    } for item in submissions],
                    use_container_width=True,
                    hide_index=True,
                )
                submission_by_id = {item["id"]: item for item in submissions}
                selected_submission_id = st.selectbox(
                    "Submission details",
                    list(submission_by_id),
                    format_func=lambda value: (
                        f"{submission_by_id[value]['student_name']} · "
                        f"{submission_by_id[value]['submitted_at']}"
                    ),
                    key="admin_submission_detail",
                )
                selected_submission = submission_by_id[selected_submission_id]
                st.markdown("**Student response**")
                st.text(selected_submission["submission_text"])
                st.markdown("**Teacher feedback**")
                st.text(selected_submission["teacher_feedback"] or "No feedback recorded.")
            else:
                st.info("No submissions have been received for this assignment.")
    else:
        st.info("No assignments have been created.")

    st.divider()
    st.subheader("Issued certificates")
    try:
        admin_certificates = db.get_admin_certificates(admin_session)
    except (PermissionError, sqlite3.Error) as error:
        st.error(f"Unable to load certificates: {error}")
    else:
        if admin_certificates:
            st.dataframe(
                [{
                    "Student": item["student_name"],
                    "Course": item["course_title"],
                    "Certificate code": item["certificate_code"],
                    "Issue date": item["issue_date"],
                    "Honors": item["grade_honors"],
                } for item in admin_certificates],
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("No certificates have been issued.")

    st.divider()
    st.subheader("Certificate approvals — Admin-managed courses")
    st.caption(
        "Students with a teacher-approved PASS Final Exam result who are "
        "eligible for a certificate. Admin approval is a separate stage "
        "from teacher result approval and is recorded under the admin "
        "account, not a teacher."
    )
    try:
        cert_candidates = db.get_admin_certificate_approval_candidates(admin_session)
    except (PermissionError, RuntimeError, sqlite3.Error) as error:
        st.error(f"Unable to load certificate approval candidates: {error}")
        cert_candidates = []
    pending = [c for c in cert_candidates if not c["admin_approved"]]
    if pending:
        st.dataframe(
            [{
                "Student": c["student_name"],
                "Email": c["student_email"],
                "Course": c["course_title"],
                "Exam score": f"{c['total_awarded']}/{c['total_max']}",
                "Percentage": c["percentage"],
            } for c in pending],
            use_container_width=True,
            hide_index=True,
        )
        labels = [
            f"{c['student_name']} — {c['course_title']} "
            f"({c['student_id']}/{c['course_id']})"
            for c in pending
        ]
        choice = st.selectbox(
            "Approve certificate for", labels, key="admin_cert_candidate")
        cert_note = st.text_input(
            "Approval note (optional)", key="admin_cert_note")
        if st.button("Approve certificate", key="admin_cert_approve"):
            selected = pending[labels.index(choice)]
            try:
                outcome = db.approve_certificate_as_admin(
                    admin_session, selected["student_id"],
                    selected["course_id"], cert_note)
            except (PermissionError, RuntimeError, ValueError, sqlite3.Error) as error:
                st.error(f"Certificate approval failed: {error}")
            else:
                if outcome.get("already_issued"):
                    st.info("A certificate was already issued for this student and course.")
                else:
                    st.success(
                        f"Certificate approved and issued: {outcome['certificate_code']}")
                st.rerun()
    else:
        st.info("No students are awaiting certificate approval.")

if section == "Final Examinations":
    st.subheader("Final Examination overview")
    st.caption(
        "Course-wise papers, submissions, approval status and examination "
        "monitoring audit counts."
    )
    try:
        exam_overview = db.get_admin_final_exam_overview(admin_session)
    except (PermissionError, sqlite3.Error) as error:
        st.error(f"Unable to load Final Examination overview: {error}")
        exam_overview = {"papers": [], "submissions": [], "proctoring_counts": {}}

    if exam_overview["papers"]:
        st.markdown("#### Papers")
        st.dataframe(
            [{
                "Paper": p["id"],
                "Course": p["course_title"],
                "Title": p["title"],
                "Status": p["status"],
                "Marks": p["total_marks"],
                "Duration": p["duration_minutes"],
                "Source": p["generated_by"],
            } for p in exam_overview["papers"]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No Final Examination papers are recorded.")

    st.markdown("#### Submissions")
    if exam_overview["submissions"]:
        st.dataframe(
            [{
                "Submission": s["id"],
                "Paper": s["paper_id"],
                "Student": s["student_name"],
                "Attempt": s["attempt_no"],
                "Status": s["status"],
                "Marks": (
                    f"{fmt_marks(s['total_awarded'])}/{fmt_marks(s['total_max'])}"
                    if s["total_awarded"] is not None else "—"
                ),
                "Percentage": fmt_marks(s["percentage"]),
                "Result": s["result"],
            } for s in exam_overview["submissions"]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No Final Examination submissions are recorded.")

    st.markdown("#### Monitoring audit")
    counts = exam_overview["proctoring_counts"]
    if counts:
        st.dataframe(
            [{"Event": name, "Count": count}
             for name, count in sorted(counts.items())],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No monitoring events are recorded.")

if section == "Reports & Analytics":
    st.subheader("Course and assignment analytics")
    report_rows = db.get_admin_enrollments(admin_session)
    if report_rows:
        progress_frame = pd.DataFrame(report_rows)
        progress_frame["progress_pct"] = pd.to_numeric(
            progress_frame["progress_pct"], errors="coerce"
        )
        progress_frame.loc[
            ~progress_frame["progress_pct"].between(0, 100),
            "progress_pct",
        ] = float("nan")
        course_summary = (
            progress_frame.groupby("course_title", as_index=False)
            .agg(
                enrollments=("enrollment_id", "count"),
                average_progress=("progress_pct", "mean"),
            )
            .sort_values("course_title")
        )
        course_summary["average_progress"] = course_summary["average_progress"].round(1)
        st.dataframe(course_summary, use_container_width=True, hide_index=True)
        chart_rows = course_summary.dropna(subset=["average_progress"])
        if chart_rows.empty:
            st.info("No finite course progress values are available to chart.")
        else:
            st.plotly_chart(
                px.bar(
                    chart_rows,
                    x="course_title",
                    y="average_progress",
                    range_y=[0, 100],
                    labels={
                        "course_title": "Course",
                        "average_progress": "Average progress (%)",
                    },
                ),
                use_container_width=True,
            )
    else:
        st.info("There is no enrollment data to report yet.")
    st.subheader("Assignments")
    if assignments:
        st.dataframe(
            [{
                "Assignment": item["title"],
                "Course": item["course_title"],
                "Teacher": item["teacher_name"],
                "Due": item["due_date"],
                "Submissions": item["submission_count"],
                "Maximum XP": item["max_xp"],
            } for item in assignments],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No assignments have been created.")

    st.subheader("Faculty Performance Analytics")
    st.caption(
        "Descriptive statistics per academic program. Academic courses are grouped "
        "by program; legacy and skill courses are reported under 'General / Open'. "
        "No rankings or performance judgments are generated."
    )
    try:
        faculty_summary = db.get_faculty_performance_summary()
    except (sqlite3.Error, AttributeError) as err:
        st.error(f"Could not load faculty analytics: {err}")
        faculty_summary = {"programs": [], "teachers": []}

    for prog in faculty_summary.get("programs", []):
        has_data = prog["has_data"]
        with st.expander(
            f"{prog['program']} — {prog['students']} student(s), "
            f"{prog['enrollments']} enrollment(s)"
            + ("" if has_data else "  •  No Data Available"),
            expanded=prog["program"] == "General / Open" or not has_data,
        ):
            if not has_data:
                st.info("No courses or enrollments recorded for this program yet.")
                continue
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Students", prog["students"])
            m2.metric("Enrollments", prog["enrollments"])
            m3.metric("Avg progress", f"{prog['avg_progress_pct']}%" if prog["avg_progress_pct"] is not None else "No Data Available")
            m4.metric("Completed", prog["completed_enrollments"])
            m5, m6 = st.columns(2)
            m5.metric("Avg quiz score", f"{prog['avg_quiz_pct']}%" if prog["avg_quiz_pct"] is not None else "No Data Available")
            m6.metric("Courses", len(prog["courses"]))
            if prog["courses"]:
                st.dataframe([{
                    "Course": c["title"], "Type": c["course_type"],
                    "Category": c["category"] or "—", "Teacher": c["teacher_name"],
                    "Enrollments": c["enrollments"], "Submissions": c["submissions"],
                } for c in prog["courses"]], use_container_width=True, hide_index=True)

    st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
    st.markdown("<b>Teacher-wise course engagement (descriptive)</b>", unsafe_allow_html=True)
    st.caption("Owned + permission-granted courses, enrollments and submissions. Counts only — not a performance ranking.")
    if faculty_summary.get("teachers"):
        st.dataframe([{
            "Teacher": t["teacher_name"],
            "Owned courses": t["owned_courses"],
            "Permission-granted": t["permitted_courses"],
            "Managed courses": t["managed_courses"],
            "Enrollments": t["enrollments"],
            "Submissions": t["submissions"],
        } for t in faculty_summary["teachers"]], use_container_width=True, hide_index=True)
    else:
        st.info("No teacher-course data available.")

if section == "User Management":
    st.subheader("User Management")
    st.caption(
        "Search, inspect linked records, and permanently delete student, "
        "teacher, or parent accounts. Deletion is transactional and cannot "
        "be undone."
    )

    account_type = st.radio(
        "Account type",
        ["Students", "Teachers", "Parents"],
        horizontal=True,
        key="um_type",
    )
    search_term = st.text_input(
        "Search by name or email", key="um_search"
    ).strip().lower()

    users = []
    if account_type == "Students":
        users = [
            {"id": s["id"], "name": s["name"], "email": s["email"],
             "detail": s.get("program_code") or s.get("learner_category") or "",
             "status": "Active"}
            for s in students
        ]
    elif account_type == "Teachers":
        users = [
            {"id": t["id"], "name": t["name"], "email": t["email"],
             "detail": t.get("department") or "", "status": "Active"}
            for t in teachers
        ]
    else:
        try:
            parents = db.get_admin_parents(admin_session)
        except (PermissionError, sqlite3.Error) as error:
            st.error(str(error))
            parents = []
        users = [
            {"id": p["id"], "name": p["parent_name"], "email": p["parent_email"],
             "detail": f"Linked student: {p['student_name'] or 'unknown'}",
             "status": "Active"}
            for p in parents
        ]

    filtered = [
        u for u in users
        if not search_term or search_term in u["name"].lower()
        or search_term in u["email"].lower()
    ]
    if filtered:
        st.dataframe(
            [{"ID": u["id"], "Name": u["name"], "Email": u["email"],
              "Details": u["detail"], "Status": u["status"]}
             for u in filtered],
            use_container_width=True, hide_index=True,
        )
    else:
        st.info("No matching accounts found.")

    user_type_key = {"Students": "student", "Teachers": "teacher", "Parents": "parent"}[account_type]
    user_options = {u["id"]: u for u in filtered}
    if not user_options:
        st.stop()

    selected_id = st.selectbox(
        "Select an account",
        list(user_options),
        format_func=lambda v: f"{user_options[v]['name']} · {user_options[v]['email']}",
        key="um_selected",
    )
    selected = user_options[selected_id]

    st.markdown("**Linked records**")
    try:
        counts = db.get_admin_user_link_counts(admin_session, user_type_key, selected_id)
    except (LookupError, PermissionError, sqlite3.Error, ValueError) as error:
        st.error(str(error))
        st.stop()
    if counts:
        st.dataframe(
            [{"Category": k, "Records": v}
             for k, v in counts.items() if not k.startswith("_")],
            use_container_width=True, hide_index=True,
        )

    blocking = counts.get("_blocking", 0)
    needs_reassign = account_type == "Teachers" and blocking > 0
    reassign_id = None
    if needs_reassign:
        st.warning(
            f"This teacher owns {blocking} course/assignment/paper record(s). "
            "Choose another teacher to take ownership before deletion."
        )
        other_teachers = [t for t in teachers if t["id"] != selected_id]
        if other_teachers:
            reassign_id = st.selectbox(
                "Reassign owned content to",
                [t["id"] for t in other_teachers],
                format_func=lambda v: next(
                    t["name"] for t in other_teachers if t["id"] == v
                ),
                key="um_reassign",
            )
        else:
            st.error("No other teacher account exists to receive ownership.")

    st.error(
        f"⚠️ PERMANENT DELETION: account '{selected['name']}' "
        f"({selected['email']}, ID {selected['id']}) and all dependent "
        "records listed above will be removed immediately and cannot be "
        "recovered."
    )
    confirm = st.checkbox(
        "I understand this is permanent and want to delete this account",
        key="um_confirm",
    )
    flash = st.session_state.pop("um_flash", None)
    if flash:
        st.success(flash)
    col_del, col_cancel = st.columns(2)
    with col_del:
        do_delete = st.button(
            "Delete account permanently", type="primary",
            disabled=not confirm or (needs_reassign and reassign_id is None),
            key="um_delete",
        )
    with col_cancel:
        if st.button("Cancel", key="um_cancel"):
            st.session_state.pop("um_confirm", None)
            st.rerun()

    if do_delete:
        try:
            if user_type_key == "student":
                db.delete_admin_student(admin_session, selected_id)
            elif user_type_key == "teacher":
                db.delete_admin_teacher(admin_session, selected_id, reassign_id)
            else:
                db.delete_admin_parent(admin_session, selected_id)
        except (LookupError, PermissionError, ValueError, sqlite3.Error) as error:
            st.error(f"Deletion blocked: {error}")
        else:
            label = {
                "student": "Student", "teacher": "Teacher", "parent": "Parent",
            }[user_type_key]
            st.session_state["um_flash"] = (
                f"{label} account deleted successfully: "
                f"{selected['name']} (ID {selected['id']})."
            )
            st.session_state.pop("um_confirm", None)
            st.session_state.pop("um_selected", None)
            st.rerun()
