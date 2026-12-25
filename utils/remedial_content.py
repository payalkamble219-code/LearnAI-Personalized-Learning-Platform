"""Deterministic remedial lesson builder (Phase 2b R1).

Builds Basic -> Intermediate -> Advanced lessons purely from stored
evidence: the student's actual missed quiz questions (prompt, the wrong
answer they chose, the correct answer, the teacher explanation), the
topic's study notes/concepts, and existing topic resources. No external
AI calls, no invented URLs, no fabricated claims - every statement is
traceable to stored data.
"""

LEVELS = (
    {"level": 1, "name": "Basic", "tagline": "Core ideas in simple language"},
    {"level": 2, "name": "Intermediate", "tagline": "Understand why the wrong answers tempt you"},
    {"level": 3, "name": "Advanced", "tagline": "Apply the concept to new situations"},
)

_LANG = {
    "English": {
        "basic_tag": "Core ideas in simple language",
        "intermediate_tag": "Understand why the wrong answers tempt you",
        "advanced_tag": "Apply the concept to new situations",
        "intro": "Let's revisit **{topic}** ({chapter} · {course}) slowly, in plain language{cycle_tag}. In your quiz, some answers missed the mark - here is exactly where the confusion was and what the correct idea is.",
        "where_slipped": "**Where you slipped:**",
        "read_again": "Read the correct answer and the explanation once more, then cover them and say the idea aloud in your own words.",
        "important": "**Important concepts to keep in mind:**",
        "notes": "**From your study notes:**",
        "try_basic": "**Try it yourself:** pick one question above. Without looking, write one sentence explaining why the correct answer is right and why your earlier choice was not.",
        "try_basic_cycle": " This is a fresh review round - explain it differently than last time.",
        "intermediate": "**{name} level - spot the trap.**\n\nWrong options are usually *almost* right. For each miss below, identify what makes the tempting answer different from the correct one:\n\n",
        "worked": "**Worked comparison:**",
        "tempting": "Tempting but incorrect",
        "correct": "Correct",
        "try_intermediate": "**Try it yourself:** for each question above, write one sentence describing the *difference* between the tempting answer and the correct one - not just which is right.",
        "advanced": "**{name} level - use it in new situations.**\n\nMastery means you can apply **{topic}** to questions you have not seen before. The questions below are the ones you missed; now practise explaining each correct answer as if you were teaching it to a friend.",
        "app_prompt": "**Application prompt:**",
        "final_ex": "**Final exercise:** invent a brand-new example or scenario that uses {topic}. Write what the correct answer would be and why. If you can do that, you are ready for the retest.",
        "question": "**Question:**",
        "your_answer": "Your quiz answer",
        "correct_answer": "Correct answer",
        "why": "Why",
        "no_answer": "(no answer)",
        "review": "Review the core ideas of {topic}.",
        "quick_check": "Quick check: which statement best describes {topic}?",
    },
    "Hindi": {
        "basic_tag": "सरल भाषा में मुख्य विचार",
        "intermediate_tag": "समझें कि गलत विकल्प क्यों आकर्षक लगते हैं",
        "advanced_tag": "अवधारणा को नई स्थितियों में लागू करें",
        "intro": "आइए **{topic}** ({chapter} · {course}) को धीरे-धीरे, सरल भाषा में फिर से समझें{cycle_tag}। आपकी क्विज़ में कुछ उत्तर गलत हुए - यहाँ बताया गया है कि भ्रम कहाँ हुआ और सही विचार क्या है।",
        "where_slipped": "**जहाँ गलती हुई:**",
        "read_again": "सही उत्तर और उसका कारण एक बार फिर पढ़ें, फिर बिना देखे अपने शब्दों में समझाएँ।",
        "important": "**ध्यान रखने योग्य महत्वपूर्ण अवधारणाएँ:**",
        "notes": "**आपके अध्ययन नोट्स से:**",
        "try_basic": "**खुद प्रयास करें:** ऊपर दिए किसी एक प्रश्न को चुनें। बिना देखे एक वाक्य लिखें कि सही उत्तर सही क्यों है और आपका पिछला चुनाव क्यों गलत था।",
        "try_basic_cycle": " यह नया रिव्यू राउंड है - इसे पिछली बार से अलग तरीके से समझाएँ।",
        "intermediate": "**{name} स्तर - भ्रम पहचानें।**\n\nगलत विकल्प अक्सर *लगभग* सही लगते हैं। नीचे हर गलती के लिए पहचानें कि आकर्षक उत्तर और सही उत्तर में क्या अंतर है:\n\n",
        "worked": "**तुलनात्मक उदाहरण:**",
        "tempting": "आकर्षक लेकिन गलत",
        "correct": "सही",
        "try_intermediate": "**खुद प्रयास करें:** ऊपर के हर प्रश्न के लिए एक वाक्य लिखें जो आकर्षक उत्तर और सही उत्तर का *अंतर* बताए - सिर्फ यह नहीं कि कौन सा सही है।",
        "advanced": "**{name} स्तर - नई स्थितियों में उपयोग करें।**\n\nनिपुणता का मतलब है कि आप **{topic}** को नए प्रश्नों में लागू कर सकें। नीचे वे प्रश्न हैं जिनमें गलती हुई; अब हर सही उत्तर को ऐसे समझाएँ जैसे आप किसी मित्र को पढ़ा रहे हों।",
        "app_prompt": "**प्रयोग प्रश्न:**",
        "final_ex": "**अंतिम अभ्यास:** {topic} का उपयोग करते हुए एक बिल्कुल नया उदाहरण या स्थिति बनाइए। सही उत्तर क्या होगा और क्यों - लिखिए। अगर आप यह कर सकते हैं, तो आप रीटेस्ट के लिए तैयार हैं।",
        "question": "**प्रश्न:**",
        "your_answer": "आपका क्विज़ उत्तर",
        "correct_answer": "सही उत्तर",
        "why": "क्यों",
        "no_answer": "(कोई उत्तर नहीं)",
        "review": "{topic} के मुख्य विचारों की समीक्षा करें।",
        "quick_check": "त्वरित जाँच: {topic} का सबसे अच्छा वर्णन कौन सा है?",
    },
    "Marathi": {
        "basic_tag": "सोप्या भाषेत मुख्य कल्पना",
        "intermediate_tag": "चुकीचे पर्याय का आकर्षक वाटतात ते समजून घ्या",
        "advanced_tag": "संकल्पना नवीन परिस्थितींमध्ये वापरा",
        "intro": "चला **{topic}** ({chapter} · {course}) हळूहळू, सोप्या भाषेत पुन्हा समजून घेऊ{cycle_tag}. तुमच्या क्विझमध्ये काही उत्तरे चुकली - गोंधळ कुठे झाला आणि योग्य कल्पना काय आहे ते येथे दिले आहे.",
        "where_slipped": "**कुठे चूक झाली:**",
        "read_again": "योग्य उत्तर आणि त्याचे स्पष्टीकरण पुन्हा वाचा, मग न पाहता स्वतःच्या शब्दांत सांगा.",
        "important": "**लक्षात ठेवण्याच्या महत्त्वाच्या संकल्पना:**",
        "notes": "**तुमच्या अभ्यास नोट्समधून:**",
        "try_basic": "**स्वतः प्रयत्न करा:** वरील एका प्रश्नाची निवड करा. न पाहता एक वाक्य लिहा की योग्य उत्तर का बरोबर आहे आणि तुमची आधीची निवड का चुकीची होती.",
        "try_basic_cycle": " ही नवीन पुनरावलोकन फेरी आहे - मागच्या वेळीपेक्षा वेगळ्या प्रकारे समजावून सांगा.",
        "intermediate": "**{name} स्तर - सापळा ओळखा.**\n\nचुकीचे पर्याय सहसा *जवळजवळ* बरोबर वाटतात. खालील प्रत्येक चुकीसाठी आकर्षक उत्तर आणि योग्य उत्तर यात काय फरक आहे ते ओळखा:\n\n",
        "worked": "**तुलनात्मक उदाहरण:**",
        "tempting": "आकर्षक पण चुकीचे",
        "correct": "बरोबर",
        "try_intermediate": "**स्वतः प्रयत्न करा:** वरील प्रत्येक प्रश्नासाठी आकर्षक उत्तर आणि योग्य उत्तर यातील *फरक* सांगणारे एक वाक्य लिहा - फक्त कोणते बरोबर ते नाही.",
        "advanced": "**{name} स्तर - नवीन परिस्थितींमध्ये वापरा.**\n\nप्रावीण्य म्हणजे तुम्ही **{topic}** नवीन प्रश्नांमध्ये वापरू शकता. खाली तुमचे चुकलेले प्रश्न आहेत; आता प्रत्येक योग्य उत्तर एखाद्या मित्राला शिकवताना जसे समजावाल तसे समजावून सांगा.",
        "app_prompt": "**उपयोजन प्रश्न:**",
        "final_ex": "**अंतिम सराव:** {topic} वापरून एक पूर्ण नवीन उदाहरण किंवा परिस्थिती तयार करा. योग्य उत्तर काय असेल आणि का ते लिहा. हे जमले तर तुम्ही रीटेस्टसाठी तयार आहात.",
        "question": "**प्रश्न:**",
        "your_answer": "तुमचे क्विझ उत्तर",
        "correct_answer": "योग्य उत्तर",
        "why": "का",
        "no_answer": "(उत्तर नाही)",
        "review": "{topic} च्या मुख्य कल्पनांचे पुनरावलोकन करा.",
        "quick_check": "द्रुत तपासणी: {topic} चे सर्वोत्तम वर्णन कोणते?",
    },
}

_MAX_FEATURED = 3


def _clip(text, limit=600):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "..."


def _lang_pack(language):
    lang = str(language or "English").strip().lower()
    if lang in {"hi", "hindi"}:
        return "Hindi", _LANG["Hindi"]
    if lang in {"mr", "marathi"}:
        return "Marathi", _LANG["Marathi"]
    return "English", _LANG["English"]


def _evidence_block(item, t=None):
    t = t or _LANG["English"]
    parts = [
        f"{t['question']} {item['prompt']}",
        f"- {t['your_answer']}: **{item['selected_text'] or t['no_answer']}**",
        f"- {t['correct_answer']}: **{item['correct_text'] or item['correct_answer_id']}**",
    ]
    if item.get("explanation"):
        parts.append(f"- {t['why']}: {item['explanation']}")
    return "\n".join(parts)


def _check_from_evidence(item):
    """Reuse a missed question (with its real options) as the check."""
    return {
        "prompt": item["prompt"],
        "options": item["options"],
        "correct_answer": item["correct_answer_id"],
        "explanation": item.get("explanation", ""),
        "source_question_id": item.get("question_id"),
    }


def build_remedial_lessons(
    *,
    topic_title,
    chapter_title,
    course_title,
    topic_notes="",
    important_concepts="",
    evidence=None,
    resources=None,
    cycle=0,
    language="English",
):
    """Return 3 lesson dicts (levels 1-3) for one remedial plan."""
    lang_name, t = _lang_pack(language)
    cycle_no = int(cycle or 0) + 1
    cycle_tag = f" (Review cycle {cycle_no})" if cycle_no > 1 else ""
    evidence = [e for e in (evidence or []) if e.get("prompt")]
    resources = [r for r in (resources or []) if isinstance(r, dict)]
    featured = evidence[:_MAX_FEATURED]
    if not featured:
        featured = [{
            "prompt": t["review"].format(topic=topic_title),
            "selected_text": "",
            "correct_text": "",
            "correct_answer_id": "",
            "explanation": "",
            "options": [],
            "question_id": None,
        }]

    notes_excerpt = _clip(topic_notes)
    concepts = _clip(important_concepts, 400)
    level_tags = {1: t["basic_tag"], 2: t["intermediate_tag"], 3: t["advanced_tag"]}

    lessons = []
    for spec in LEVELS:
        level = spec["level"]
        sections = []

        if level == 1:
            intro = t["intro"].format(topic=topic_title, chapter=chapter_title, course=course_title, cycle_tag=cycle_tag)
            sections.append({"type": "explanation", "text": intro})
            for item in featured:
                sections.append({
                    "type": "explanation",
                    "text": (
                        f"{t['where_slipped']}\n\n{_evidence_block(item, t)}\n\n"
                        f"{t['read_again']}"
                    ),
                })
            if concepts:
                sections.append({"type": "explanation", "text": f"{t['important']}\n\n{concepts}"})
            if notes_excerpt:
                sections.append({"type": "example", "text": f"{t['notes']}\n\n{notes_excerpt}"})
            sections.append({
                "type": "exercise",
                "text": t["try_basic"] + (t["try_basic_cycle"] if cycle_no > 1 else ""),
            })
        elif level == 2:
            trap_lines = []
            for item in featured:
                trap_lines.append(
                    f"- {t['your_answer']}: **{item['selected_text'] or t['no_answer']}**; "
                    f"{t['correct_answer']}: **{item['correct_text'] or item['correct_answer_id']}**. "
                    + (item["explanation"] or "")
                )
            sections.append({
                "type": "explanation",
                "text": t["intermediate"].format(name=spec["name"]) + "\n".join(trap_lines),
            })
            second = featured[1] if len(featured) > 1 else featured[0]
            sections.append({
                "type": "example",
                "text": (
                    f"{t['worked']}\n\n"
                    f"{t['question']} {second['prompt']}\n\n"
                    f"- {t['tempting']}: {second['selected_text'] or t['no_answer']}\n"
                    f"- {t['correct']}: {second['correct_text'] or second['correct_answer_id']}\n\n"
                    + (second.get("explanation") or "")
                ),
            })
            sections.append({"type": "exercise", "text": t["try_intermediate"]})
        else:
            sections.append({
                "type": "explanation",
                "text": t["advanced"].format(name=spec["name"], topic=topic_title),
            })
            for item in featured:
                sections.append({
                    "type": "example",
                    "text": (
                        f"{t['app_prompt']} {item['prompt']}\n\n"
                        f"{t['correct_answer']}: **{item['correct_text'] or item['correct_answer_id']}** - "
                        + (item.get("explanation") or "")
                    ),
                })
            sections.append({"type": "exercise", "text": t["final_ex"].format(topic=topic_title)})

        check_item = evidence[(level - 1) % len(evidence)] if evidence else None
        check = _check_from_evidence(check_item) if check_item and check_item.get("options") else None
        if check is None:
            check = {
                "prompt": t["quick_check"].format(topic=topic_title),
                "options": [],
                "correct_answer": "",
                "explanation": "",
                "source_question_id": None,
                "unavailable": True,
            }

        lessons.append({
            "level": level,
            "name": spec["name"],
            "tagline": level_tags[level] + cycle_tag,
            "title": f"{spec['name']}: {topic_title}{cycle_tag}",
            "sections": sections,
            "resources": resources,
            "check": check,
        })
    return lessons
