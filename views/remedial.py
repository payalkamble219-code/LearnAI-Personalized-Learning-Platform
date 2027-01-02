import sqlite3

import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx
from urllib.parse import parse_qs, urlparse
import re

from utils.remedial_translation import translate_remedial_content
from utils.ui_theme import apply_custom_theme, render_sidebar_header
from utils.learning_insights import detect_course_quiz_weakness
import database.data as db


_UI_TEXT = {
    "English": {
        "page_title": "Remedial Learning",
        "page_intro": (
            "Personalized re-teaching for topics where your quiz answers show "
            "repeated misses. Lessons build from Basic to Advanced, and each "
            "level ends with a quick understanding check."
        ),
        "language": "Remedial language",
        "plans": "Your remedial plans",
        "revision_topics": "Topics needing revision",
        "no_plans": (
            "No remedial plans yet. When a topic quiz shows repeated misses, "
            "a plan can be started below."
        ),
        "no_gaps": (
            "No topic currently meets the evidence threshold for remedial "
            "learning. Keep practicing!"
        ),
        "plan_exists": "A remedial plan already exists — see it above.",
        "start_plan": "🩹 Start Remedial Learning",
        "cycle": "Cycle {cycle}",
        "mastered": "🏆 Mastered",
        "retest_ready": "Retest ready",
        "level": "Level {level}/3",
        "why_revision": "Why revision: {evidence} — flagged only after repeated misses.",
        "done": "Done",
        "current": "Current",
        "locked": "Locked",
        "cycle_complete": (
            "Cycle {cycle} lessons are complete — take the fresh retest below "
            "to prove mastery."
        ),
        "learning_resources": "Learning resources",
        "open_resource": "Open {resource}",
        "watch_video": "▶ Watch video: {title}",
        "no_check": "No understanding check is available for this level yet.",
        "understanding_check": "Understanding check — answer to unlock the next level.",
        "submit_answer": "Submit answer",
        "your_answer": "Your answer",
        "select_answer": "Please select an answer.",
        "all_complete": "🎉 All remedial levels complete! Your understanding checks are done.",
        "correct_unlocked": "✅ Correct! Level {level} ({name}) is now unlocked.",
        "not_quite": "Not quite — review the explanation and try again.",
        "correct_answer": "Correct answer",
        "fresh_retest": "Fresh retest — 10 new questions on this topic. Score 8/10 or higher to master it.",
        "generate_retest": "📝 Generate Fresh Retest",
        "retest_questions": "{title} — {count} questions, pass at {passing_pct}%.",
        "submit_retest": "Submit retest",
        "answer_every_question": "Please answer every question before submitting.",
        "retest_passed": "🎉 Retest passed: {score}/{total} ({percentage}%).",
        "topic_mastered": (
            "🏆 Topic mastered! Your course progress has been updated and "
            "the next topic in the syllabus is now unlocked."
        ),
        "new_cycle": (
            "🔁 A new personalized cycle (Cycle {cycle}) has started — fresh "
            "lessons targeting your latest misses are ready above."
        ),
        "keep_practicing": (
            "Keep practicing: {score}/{total} ({percentage}%). You need "
            "{mastery_pct}% to master this topic."
        ),
        "missed_review": (
            "{count} question(s) to review — check the explanations below."
        ),
        "retake_history": "Retest history",
        "attempt_summary": "{count} attempt(s) • {failed} unsuccessful cycle(s)",
        "teacher_review": (
            "🧑‍🏫 **Teacher review recommended** — after several unsuccessful "
            "cycles, consider asking your teacher or mentor to review this topic "
            "with you. You can keep learning through more cycles at any time."
        ),
        "translation_failed": (
            "{language} translation is unavailable ({reason}); this lesson is "
            "shown in its original language."
        ),
    },
    "Hindi": {
        "page_title": "उपचारात्मक सीख",
        "page_intro": (
            "जिन विषयों में आपकी क्विज़ के उत्तर बार-बार गलत हुए, उनके लिए "
            "व्यक्तिगत पुनःशिक्षण। पाठ बुनियादी से उन्नत स्तर तक जाते हैं और "
            "हर स्तर के अंत में समझ की छोटी जाँच होती है।"
        ),
        "language": "उपचारात्मक सीख की भाषा",
        "plans": "आपकी उपचारात्मक योजनाएँ",
        "revision_topics": "दोहराने वाले विषय",
        "no_plans": (
            "अभी कोई उपचारात्मक योजना नहीं है। किसी विषय की क्विज़ में बार-बार "
            "गलती होने पर नीचे योजना शुरू की जा सकती है।"
        ),
        "no_gaps": (
            "अभी कोई विषय उपचारात्मक सीख के प्रमाण मानदंड पर खरा नहीं उतरता। "
            "अभ्यास जारी रखें!"
        ),
        "plan_exists": "उपचारात्मक योजना पहले से मौजूद है — ऊपर देखें।",
        "start_plan": "🩹 उपचारात्मक सीख शुरू करें",
        "cycle": "चक्र {cycle}",
        "mastered": "🏆 महारत हासिल",
        "retest_ready": "पुनःपरीक्षा तैयार",
        "level": "स्तर {level}/3",
        "why_revision": (
            "दोहराने का कारण: {evidence} — केवल बार-बार गलती के बाद दिखाया गया।"
        ),
        "done": "पूरा",
        "current": "वर्तमान",
        "locked": "लॉक",
        "cycle_complete": (
            "चक्र {cycle} के पाठ पूरे हुए — महारत साबित करने के लिए नीचे नई "
            "पुनःपरीक्षा दें।"
        ),
        "learning_resources": "सीखने के संसाधन",
        "open_resource": "{resource} खोलें",
        "watch_video": "▶ वीडियो देखें: {title}",
        "no_check": "इस स्तर के लिए अभी समझ की जाँच उपलब्ध नहीं है।",
        "understanding_check": "समझ की जाँच — अगला स्तर खोलने के लिए उत्तर दें।",
        "submit_answer": "उत्तर जमा करें",
        "your_answer": "आपका उत्तर",
        "select_answer": "कृपया एक उत्तर चुनें।",
        "all_complete": "🎉 सभी उपचारात्मक स्तर पूरे! आपकी समझ की जाँच पूरी हुई।",
        "correct_unlocked": "✅ सही! स्तर {level} ({name}) खुल गया है।",
        "not_quite": "अभी सही नहीं — स्पष्टीकरण पढ़ें और फिर प्रयास करें।",
        "correct_answer": "सही उत्तर",
        "fresh_retest": "नई पुनःपरीक्षा — इस विषय पर 10 नए प्रश्न। महारत के लिए 8/10 या अधिक अंक पाएँ।",
        "generate_retest": "📝 नई पुनःपरीक्षा बनाएँ",
        "retest_questions": "{title} — {count} प्रश्न, उत्तीर्ण होने के लिए {passing_pct}%।",
        "submit_retest": "पुनःपरीक्षा जमा करें",
        "answer_every_question": "जमा करने से पहले हर प्रश्न का उत्तर दें।",
        "retest_passed": "🎉 पुनःपरीक्षा उत्तीर्ण: {score}/{total} ({percentage}%)।",
        "topic_mastered": (
            "🏆 विषय में महारत हासिल! आपकी पाठ्यक्रम प्रगति अपडेट हो गई है और "
            "पाठ्यक्रम का अगला विषय खुल गया है।"
        ),
        "new_cycle": (
            "🔁 नया व्यक्तिगत चक्र (चक्र {cycle}) शुरू हुआ — आपकी नवीनतम गलतियों "
            "पर आधारित नए पाठ ऊपर उपलब्ध हैं।"
        ),
        "keep_practicing": (
            "अभ्यास जारी रखें: {score}/{total} ({percentage}%)। इस विषय में "
            "महारत के लिए {mastery_pct}% चाहिए।"
        ),
        "missed_review": "दोहराने के लिए {count} प्रश्न — नीचे स्पष्टीकरण देखें।",
        "retake_history": "पुनःपरीक्षा इतिहास",
        "attempt_summary": "{count} प्रयास • {failed} असफल चक्र",
        "teacher_review": (
            "🧑‍🏫 **शिक्षक से समीक्षा की सलाह** — कई असफल चक्रों के बाद इस विषय "
            "पर अपने शिक्षक या मार्गदर्शक से चर्चा करें। आप आगे भी अभ्यास कर सकते हैं।"
        ),
        "translation_failed": (
            "{language} अनुवाद उपलब्ध नहीं है ({reason}); पाठ मूल भाषा में दिखाया गया है।"
        ),
    },
    "Marathi": {
        "page_title": "उपचारात्मक शिक्षण",
        "page_intro": (
            "तुमच्या क्विझमधील उत्तरे वारंवार चुकलेल्या विषयांसाठी वैयक्तिक "
            "पुनःशिक्षण. धडे मूलभूत ते प्रगत स्तरापर्यंत जातात आणि प्रत्येक "
            "स्तराच्या शेवटी समज तपासली जाते."
        ),
        "language": "उपचारात्मक शिक्षणाची भाषा",
        "plans": "तुमच्या उपचारात्मक योजना",
        "revision_topics": "पुनरावलोकनाचे विषय",
        "no_plans": (
            "अजून उपचारात्मक योजना नाही. एखाद्या विषयाच्या क्विझमध्ये वारंवार "
            "चुका झाल्यास खाली योजना सुरू करता येते."
        ),
        "no_gaps": (
            "सध्या कोणताही विषय उपचारात्मक शिक्षणाच्या पुरावा निकषात बसत नाही. "
            "सराव सुरू ठेवा!"
        ),
        "plan_exists": "उपचारात्मक योजना आधीपासून आहे — वर पहा.",
        "start_plan": "🩹 उपचारात्मक शिक्षण सुरू करा",
        "cycle": "फेरी {cycle}",
        "mastered": "🏆 प्रभुत्व मिळवले",
        "retest_ready": "पुनर्परीक्षा तयार",
        "level": "स्तर {level}/3",
        "why_revision": (
            "पुनरावलोकनाचे कारण: {evidence} — वारंवार चुका झाल्यावरच दाखवले."
        ),
        "done": "पूर्ण",
        "current": "सध्याचा",
        "locked": "बंद",
        "cycle_complete": (
            "फेरी {cycle} चे धडे पूर्ण — प्रभुत्व सिद्ध करण्यासाठी खाली नवीन "
            "पुनर्परीक्षा द्या."
        ),
        "learning_resources": "अभ्यास संसाधने",
        "open_resource": "{resource} उघडा",
        "watch_video": "▶ व्हिडिओ पहा: {title}",
        "no_check": "या स्तरासाठी समज तपासणी अजून उपलब्ध नाही.",
        "understanding_check": "समज तपासणी — पुढचा स्तर उघडण्यासाठी उत्तर द्या.",
        "submit_answer": "उत्तर सादर करा",
        "your_answer": "तुमचे उत्तर",
        "select_answer": "कृपया एक उत्तर निवडा.",
        "all_complete": "🎉 सर्व उपचारात्मक स्तर पूर्ण! समज तपासण्या पूर्ण झाल्या.",
        "correct_unlocked": "✅ बरोबर! स्तर {level} ({name}) उघडला आहे.",
        "not_quite": "अजून बरोबर नाही — स्पष्टीकरण वाचा आणि पुन्हा प्रयत्न करा.",
        "correct_answer": "योग्य उत्तर",
        "fresh_retest": "नवीन पुनर्परीक्षा — या विषयावर 10 नवीन प्रश्न. प्रभुत्वासाठी 8/10 किंवा अधिक गुण मिळवा.",
        "generate_retest": "📝 नवीन पुनर्परीक्षा तयार करा",
        "retest_questions": "{title} — {count} प्रश्न, उत्तीर्ण होण्यासाठी {passing_pct}%.",
        "submit_retest": "पुनर्परीक्षा सादर करा",
        "answer_every_question": "सादर करण्यापूर्वी प्रत्येक प्रश्नाचे उत्तर द्या.",
        "retest_passed": "🎉 पुनर्परीक्षा उत्तीर्ण: {score}/{total} ({percentage}%).",
        "topic_mastered": (
            "🏆 विषयात प्रभुत्व मिळवले! तुमची अभ्यासक्रम प्रगती अद्ययावत झाली "
            "आहे आणि पुढचा विषय उघडला आहे."
        ),
        "new_cycle": (
            "🔁 नवीन वैयक्तिक फेरी (फेरी {cycle}) सुरू झाली — अलीकडील चुकांवर "
            "आधारित नवीन धडे वर तयार आहेत."
        ),
        "keep_practicing": (
            "सराव सुरू ठेवा: {score}/{total} ({percentage}%). या विषयात "
            "प्रभुत्वासाठी {mastery_pct}% आवश्यक आहेत."
        ),
        "missed_review": "पुनरावलोकनासाठी {count} प्रश्न — खाली स्पष्टीकरण पहा.",
        "retake_history": "पुनर्परीक्षा इतिहास",
        "attempt_summary": "{count} प्रयत्न • {failed} अयशस्वी फेऱ्या",
        "teacher_review": (
            "🧑‍🏫 **शिक्षकांकडून पुनरावलोकनाची शिफारस** — अनेक अयशस्वी फेऱ्यांनंतर "
            "या विषयाबद्दल शिक्षक किंवा मार्गदर्शकाशी बोला. तुम्ही पुढेही शिकू शकता."
        ),
        "translation_failed": (
            "{language} भाषांतर उपलब्ध नाही ({reason}); धडा मूळ भाषेत दाखवला आहे."
        ),
    },
}


def _tr(language, key, **values):
    template = _UI_TEXT.get(language, _UI_TEXT["English"]).get(key)
    if template is None:
        template = _UI_TEXT["English"].get(key, key)
    return template.format(**values)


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


def render_remedial_page():
    """Render Remedial Learning page (safe to import; no DB access unless logged in)."""
    apply_custom_theme()
    render_sidebar_header()

    user = st.session_state.get("user") if hasattr(st.session_state, "get") else None
    logged_in = bool(st.session_state.get("logged_in")) if hasattr(st.session_state, "get") else False
    if not logged_in or not isinstance(user, dict) or not user.get("id"):
        st.warning("Please sign in to access remedial learning.")
        if st.button("Proceed to Sign In"):
            if hasattr(st.session_state, "__setitem__"):
                st.session_state["logged_in"] = False
            st.rerun()
        st.stop()
        return

    student_id = user["id"]
    language_state_key = f"remedial_language_fallback_{student_id}"
    language_widget_key = f"remedial_language_{student_id}"
    try:
        stored_language = db.get_student_preferred_language(student_id)
    except sqlite3.Error:
        stored_language = "English"
    current_language = st.session_state.get(
        language_state_key, stored_language
    )
    if current_language not in {"English", "Hindi", "Marathi"}:
        current_language = "English"
    st.session_state.setdefault(language_state_key, current_language)

    st.markdown(f"""
<div class="hero-container" style="padding: 24px;">
    <h2 style="margin: 0; color: #0f172a; font-weight: 800;">{_tr(current_language, "page_title")}</h2>
    <p style="color: #475569; font-size: 0.95rem; margin-top: 6px; margin-bottom: 0;">
        {_tr(current_language, "page_intro")}
    </p>
</div>
""", unsafe_allow_html=True)

    lang_options = ["English", "Hindi", "Marathi"]
    lang_index = lang_options.index(current_language)
    selected_language = st.selectbox(
        _tr(current_language, "language"),
        lang_options,
        index=lang_index,
        key=language_widget_key,
    )
    if selected_language != current_language:
        st.session_state[language_state_key] = selected_language
        st.rerun()

    if selected_language != stored_language:
        try:
            db.set_student_preferred_language(student_id, selected_language)
        except sqlite3.Error as error:
            st.warning(
                "Language will be kept for this session, but could not be "
                f"saved to your profile: {error}"
            )

    _user = st.session_state.get("user")
    student_id = _user.get("id") if isinstance(_user, dict) else None
    if not student_id:
        st.warning("Please sign in to access remedial learning.")
        st.stop()

    LEVEL_LABELS = {
        "English": {1: "Basic", 2: "Intermediate", 3: "Advanced"},
        "Hindi": {1: "बुनियादी", 2: "मध्यम", 3: "उन्नत"},
        "Marathi": {1: "मूलभूत", 2: "मध्यम", 3: "प्रगत"},
    }

    def _level_name(level, language=selected_language):
        return LEVEL_LABELS.get(language, LEVEL_LABELS["English"]).get(level, "")

    def _evidence_summary(evidence, language):
        if isinstance(evidence, dict):
            seen, missed = evidence.get("seen", 0), evidence.get("missed", 0)
            acc = evidence.get("accuracy")
            acc_txt = f", {acc}% " + (
                "accuracy" if language == "English" else
                "सटीकता" if language == "Hindi" else "अचूकता"
            ) if acc is not None else ""
            if language == "Hindi":
                return f"{seen} में से {missed} प्रश्न गलत{acc_txt}"
            if language == "Marathi":
                return f"{seen} पैकी {missed} प्रश्न चुकले{acc_txt}"
            return f"{missed} of {seen} questions missed{acc_txt}"
        if isinstance(evidence, list):
            if language == "Hindi":
                return f"{len(evidence)} प्रश्नों को दोहराने के लिए चुना गया"
            if language == "Marathi":
                return f"{len(evidence)} प्रश्न पुनरावलोकनासाठी निवडले"
            return f"{len(evidence)} question(s) flagged for revision"
        return ""

    def _render_option_picker(prompt, options, key, language):
        """Render MCQ options; multiline/code options get fenced blocks.

        Returns the selected option id (or None). Must be called inside a form.
        """
        option_map = {str(o.get("id")): str(o.get("text", "")) for o in options}
        code_mode = any("\n" in text for text in option_map.values())
        option_label = (
            "विकल्प" if language == "Hindi" else
            "पर्याय" if language == "Marathi" else "Option"
        )
        if code_mode:
            if prompt:
                st.markdown(f"**{prompt}**")
            for oid, text in option_map.items():
                st.markdown(
                    f"**{option_label} {oid}**\n\n```python\n{text.strip()}\n```"
                )
            return st.radio(
                _tr(language, "your_answer"),
                options=list(option_map),
                format_func=lambda v: f"{option_label} {v}",
                index=None,
                key=key,
            )
        return st.radio(
            prompt,
            options=list(option_map),
            format_func=lambda v, m=option_map: m.get(v, v),
            index=None,
            key=key,
        )

    def _render_lesson(plan, lesson, result, language):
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
            st.markdown(f"**{_tr(language, 'learning_resources')}**")
            for res in resources:
                rtype = res.get("type", "link")
                title = res.get("title") or "Resource"
                url = res.get("url") or ""
                resource_label = (
                    "वीडियो" if language == "Hindi" and rtype == "video" else
                    "दुवा" if language == "Marathi" and rtype == "link" else
                    "व्हिडिओ" if language == "Marathi" and rtype == "video" else
                    "Link" if rtype == "link" else
                    "Video" if rtype == "video" else rtype.title()
                )
                st.markdown(f"- **{resource_label}:** {title}")
                if url:
                    st.link_button(
                        _tr(language, "open_resource", resource=resource_label),
                        url,
                        key=(
                            f"res_{plan['id']}_{lesson['level']}_"
                            f"{abs(hash(title)) % 99999}"
                        ),
                    )
                    if rtype == "video":
                        embed = _youtube_embed_url(url)
                        if embed:
                            vkey = (
                                f"vid_{plan['id']}_{lesson['level']}_"
                                f"{abs(hash(url)) % 99999}"
                            )
                            if st.session_state.get(vkey):
                                st.components.v1.iframe(embed, height=320)
                            elif st.button(
                                _tr(language, "watch_video", title=title),
                                key=f"{vkey}_load",
                                type="secondary",
                            ):
                                st.session_state[vkey] = True
                                st.rerun()

        check = content.get("check") or {}
        options = check.get("options") or []
        if check.get("unavailable") or not options:
            st.caption(_tr(language, "no_check"))
            return
        st.markdown(f"**{_tr(language, 'understanding_check')}**")
        option_map = {str(o.get("id")): str(o.get("text", "")) for o in options}
        form_key = f"remedial_check_{plan['id']}_{lesson['level']}"
        with st.form(form_key):
            selected = _render_option_picker(
                check.get("prompt", ""),
                options,
                f"{form_key}_answer",
                language,
            )
            submitted = st.form_submit_button(_tr(language, "submit_answer"))
        if submitted:
            if selected is None:
                st.error(_tr(language, "select_answer"))
            else:
                try:
                    attempt_result = db.submit_remedial_check(
                        student_id, plan["id"], lesson["level"], selected
                    )
                except (PermissionError, ValueError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.session_state[
                        f"remedial_result_{plan['id']}_{lesson['level']}"
                    ] = attempt_result
                    st.rerun()

        if result:
            if result["passed"]:
                if result.get("plan_completed"):
                    st.success(_tr(language, "all_complete"))
                else:
                    st.success(_tr(
                        language,
                        "correct_unlocked",
                        level=result["new_level"],
                        name=_level_name(result["new_level"], language),
                    ))
            else:
                st.warning(_tr(language, "not_quite"))
                correct_text = option_map.get(
                    result["correct_answer"], result["correct_answer"]
                )
                if "\n" in correct_text:
                    st.markdown(
                        f"**{_tr(language, 'correct_answer')}**\n\n"
                        f"```python\n{correct_text.strip()}\n```"
                    )
                else:
                    st.caption(
                        f"{_tr(language, 'correct_answer')}: {correct_text}"
                    )
                if result.get("explanation"):
                    st.caption(result["explanation"])

    def _render_plan(plan, language):
        lesson = next(
            (
                item for item in plan.get("lessons", [])
                if item["level"] == plan["current_level"]
                and item["cycle"] == plan.get("cycle_count", 0)
            ),
            None,
        )
        result = None
        if lesson and plan["status"] == "active":
            result = st.session_state.get(
                f"remedial_result_{plan['id']}_{lesson['level']}"
            )
        translated_lesson = lesson
        translated_result = result
        display_plan = dict(plan)
        if language != "English":
            payload = {
                "plan_labels": {
                    "topic_title": plan.get("topic_title", ""),
                    "course_title": plan.get("course_title", ""),
                    "chapter_title": plan.get("chapter_title", ""),
                },
                "lesson": lesson,
                "result": result,
            }
            cache_id = (
                lesson.get("id")
                or (
                    f"plan-{plan['id']}-level-{lesson['level']}-"
                    f"cycle-{lesson.get('cycle', 0)}"
                )
                if lesson else f"plan-{plan['id']}"
            )
            translated, error = translate_remedial_content(
                cache_id, payload, language
            )
            if error:
                st.warning(_tr(
                    language,
                    "translation_failed",
                    language=language,
                    reason=error,
                ))
            else:
                display_plan.update(translated["plan_labels"])
                translated_lesson = translated["lesson"]
                translated_result = translated["result"]

        evidence_txt = _evidence_summary(plan.get("evidence"), language)
        with st.container(border=True):
            head1, head2 = st.columns([3, 1])
            with head1:
                badges = [_tr(
                    language, "cycle",
                    cycle=int(plan.get("cycle_count", 0)) + 1,
                )]
                if plan.get("topic_completed"):
                    badges.append(_tr(language, "mastered"))
                st.markdown(
                    f"### 🩹 {display_plan['topic_title']}\n"
                    f"*{display_plan['course_title']} • "
                    f"{display_plan.get('chapter_title', '')}*\n\n"
                    f"`{' · '.join(badges)}`"
                )
            with head2:
                if plan["status"] == "completed":
                    st.success(_tr(language, "done"))
                elif plan["status"] == "lessons_completed":
                    st.success(_tr(language, "retest_ready"))
                else:
                    st.info(_tr(
                        language, "level", level=plan["current_level"]
                    ))
            if evidence_txt:
                st.caption(_tr(
                    language, "why_revision", evidence=evidence_txt
                ))

            st.markdown('<div id="remedial-level-marker"></div>', unsafe_allow_html=True)
            cols = st.columns(3)
            for idx, spec_level in enumerate((1, 2, 3), start=1):
                done = (
                    plan["status"] in ("lessons_completed", "completed")
                    or plan["current_level"] > spec_level
                )
                current = (
                    plan["status"] == "active"
                    and plan["current_level"] == spec_level
                )
                icon = "✅" if done else ("▶️" if current else "🔒")
                state_label = (
                    _tr(language, "done") if done else
                    _tr(language, "current") if current else
                    _tr(language, "locked")
                )
                cols[idx - 1].markdown(
                    f"**{icon} {_level_name(spec_level, language)}**\n\n"
                    f"*{state_label}*"
                )

            if plan["status"] == "active" and translated_lesson:
                st.divider()
                _render_lesson(
                    plan, translated_lesson, translated_result, language
                )
            elif plan["status"] == "lessons_completed":
                st.caption(_tr(
                    language,
                    "cycle_complete",
                    cycle=int(plan.get("cycle_count", 0)) + 1,
                ))
                _render_retest(plan, language)
            _render_history(plan, language)

    def _render_retest(plan, language):
        try:
            retest = db.get_remedial_retest_for_student(
                student_id, plan["id"]
            )
        except (PermissionError, sqlite3.Error) as error:
            st.error(str(error))
            return
        if retest is None:
            st.markdown(f"**{_tr(language, 'fresh_retest')}**")
            if st.button(
                _tr(language, "generate_retest"),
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

        result = st.session_state.get(
            f"remedial_retest_result_{retest['id']}"
        )
        display_retest = retest
        display_result = result
        if language != "English":
            translated, error = translate_remedial_content(
                retest["id"],
                {"retest": retest, "result": result},
                language,
            )
            if error:
                st.warning(_tr(
                    language,
                    "translation_failed",
                    language=language,
                    reason=error,
                ))
            else:
                display_retest = translated["retest"]
                display_result = translated["result"]

        st.markdown(f"**{_tr(language, 'retest_questions', title=display_retest['title'], count=len(display_retest['questions']), passing_pct=display_retest['passing_pct'])}**")
        form_key = f"remedial_retest_{retest['id']}"
        with st.form(form_key):
            answers = {}
            for question in display_retest["questions"]:
                answers[str(question["id"])] = _render_option_picker(
                    question["prompt"],
                    question["options"],
                    f"{form_key}_q{question['id']}",
                    language,
                )
            submitted = st.form_submit_button(
                _tr(language, "submit_retest")
            )
        if submitted:
            if any(answer is None for answer in answers.values()):
                st.error(_tr(language, "answer_every_question"))
            else:
                try:
                    result = db.submit_remedial_quiz_attempt(
                        student_id, retest["id"], answers
                    )
                except (PermissionError, ValueError, sqlite3.Error) as error:
                    st.error(str(error))
                else:
                    st.session_state[
                        f"remedial_retest_result_{retest['id']}"
                    ] = result
                    st.rerun()

        if display_result:
            if display_result["passed"]:
                st.success(_tr(
                    language,
                    "retest_passed",
                    score=display_result["score"],
                    total=display_result["total_marks"],
                    percentage=display_result["percentage"],
                ))
                if display_result.get("topic_completed"):
                    st.success(_tr(language, "topic_mastered"))
            else:
                if display_result.get("new_cycle"):
                    st.info(_tr(
                        language,
                        "new_cycle",
                        cycle=display_result["new_cycle"] + 1,
                    ))
                st.warning(_tr(
                    language,
                    "keep_practicing",
                    score=display_result["score"],
                    total=display_result["total_marks"],
                    percentage=display_result["percentage"],
                    mastery_pct=display_result["mastery_pct"],
                ))
            feedback = display_result.get("feedback", [])
            missed = sum(1 for item in feedback if not item["correct"])
            st.caption(_tr(language, "missed_review", count=missed))
            for item in feedback:
                if not item["correct"]:
                    st.caption(
                        f"{_tr(language, 'correct_answer')}: "
                        f"{item['correct_answer']} — {item['explanation']}"
                    )

    def _render_history(plan, language):
        """Retest history and teacher-review recommendation (display only)."""
        try:
            history = db.get_remedial_attempt_history(
                student_id, plan["id"]
            )
        except (PermissionError, sqlite3.Error) as error:
            st.error(f"Could not load retest history: {error}")
            return
        if not history:
            return
        failed = sum(1 for item in history if not item["passed"])
        st.markdown(f"**{_tr(language, 'retake_history')}**")
        for item in history:
            mark = "✅" if item["passed"] else "❌"
            st.caption(
                f"{mark} {item['score']}/{item['total_marks']} "
                f"({item['percentage']}%) — {item['attempted_at']}"
            )
        st.caption(_tr(
            language, "attempt_summary",
            count=len(history), failed=failed,
        ))
        if failed >= 3:
            st.warning(_tr(language, "teacher_review"))

    plans = db.get_student_remedial_plans(student_id)
    target_topic_id = st.session_state.pop("remedial_topic_id", None) if hasattr(st.session_state, "pop") else None
    if target_topic_id is not None:
        if not any(p["topic_id"] == target_topic_id for p in plans):
            try:
                db.get_or_create_remedial_plan(student_id, int(target_topic_id))
            except (PermissionError, ValueError, sqlite3.Error) as error:
                st.info(str(error))
            else:
                plans = db.get_student_remedial_plans(student_id)

    st.markdown(
        f"<h3 style='color: #0f172a; font-weight: 800;'>"
        f"{_tr(selected_language, 'plans')}</h3>",
        unsafe_allow_html=True,
    )
    if plans:
        for plan in plans:
            full = db.get_remedial_plan_for_student(
                student_id, plan["id"],
                lessons_cycle=plan.get("cycle_count", 0),
            )
            if full["status"] == "active":
                cur = full["current_level"]
                current_lesson = next(
                    (
                        item for item in full.get("lessons", [])
                        if item["level"] == cur
                        and item["cycle"] == full.get("cycle_count", 0)
                    ),
                    None,
                )
                if current_lesson and current_lesson.get("source") != "gemini":
                    try:
                        upgraded = db.upgrade_remedial_lesson(
                            student_id, full["id"], cur
                        )
                    except Exception:
                        upgraded = None
                    if upgraded and upgraded.get("source") == "gemini":
                        for item in full["lessons"]:
                            if (
                                item["level"] == cur
                                and item["cycle"] == full.get("cycle_count", 0)
                            ):
                                item["content"] = upgraded["content"]
                                item["source"] = "gemini"
            _render_plan(full, selected_language)
    else:
        st.info(_tr(selected_language, "no_plans"))

    st.markdown("<div style='height: 16px;'></div>", unsafe_allow_html=True)
    st.markdown(
        f"<h3 style='color: #0f172a; font-weight: 800;'>"
        f"{_tr(selected_language, 'revision_topics')}</h3>",
        unsafe_allow_html=True,
    )

    weakness = detect_course_quiz_weakness(student_id, use_gemini=False)
    planned_topic_ids = {plan["topic_id"] for plan in plans}

    if weakness["insufficient_data"]:
        st.info(weakness["insufficient_reason"])
    elif not weakness["gaps"]:
        st.success(_tr(selected_language, "no_gaps"))
    else:
        for gap in weakness["gaps"]:
            with st.container(border=True):
                st.markdown(f"**{gap['topic']}** — {gap['evidence']}")
                if gap["topic_id"] in planned_topic_ids:
                    st.caption(_tr(selected_language, "plan_exists"))
                elif st.button(
                    _tr(selected_language, "start_plan"),
                    key=f"start_remedial_{gap['topic_id']}",
                ):
                    try:
                        db.get_or_create_remedial_plan(
                            student_id, gap["topic_id"]
                        )
                    except (PermissionError, ValueError, sqlite3.Error) as error:
                        st.error(str(error))
                    else:
                        st.rerun()

    return



# Streamlit executes page modules as scripts; importing this module stays safe.
if get_script_run_ctx(suppress_warning=True) is not None:
    render_remedial_page()
