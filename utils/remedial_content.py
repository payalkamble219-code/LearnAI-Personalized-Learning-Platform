"""Deterministic remedial lesson builder (Phase 2b R1).

Builds Basic -> Intermediate -> Advanced lessons purely from stored
evidence: the student's actual missed quiz questions (prompt, the wrong
answer they chose, the correct answer, the teacher explanation), the
topic's study notes/concepts, and existing topic resources. No external
AI calls, no invented URLs, no fabricated claims — every statement is
traceable to stored data.
"""

LEVELS = (
    {"level": 1, "name": "Basic", "tagline": "Core ideas in simple language"},
    {"level": 2, "name": "Intermediate", "tagline": "Understand why the wrong answers tempt you"},
    {"level": 3, "name": "Advanced", "tagline": "Apply the concept to new situations"},
)

_MAX_FEATURED = 3


def _clip(text, limit=600):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def _evidence_block(item):
    parts = [
        f"**Question:** {item['prompt']}",
        f"- Your quiz answer: **{item['selected_text'] or '(no answer)'}**",
        f"- Correct answer: **{item['correct_text'] or item['correct_answer_id']}**",
    ]
    if item.get("explanation"):
        parts.append(f"- Why: {item['explanation']}")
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
):
    """Return 3 lesson dicts (levels 1-3) for one remedial plan.

    evidence: list of missed-question dicts with keys prompt,
    selected_text, correct_text, correct_answer_id, explanation,
    options ([{id, text}]), question_id — already deduplicated, newest
    attempt preferred. resources: list of {type, title, url}.
    cycle: 0 for the first remedial round, >=1 for re-teaching cycles —
    later cycles get visibly different framing so content is never an
    unchanged repeat of the previous cycle.
    """
    cycle_no = int(cycle or 0) + 1
    cycle_tag = f" (Review cycle {cycle_no})" if cycle_no > 1 else ""
    evidence = [e for e in (evidence or []) if e.get("prompt")]
    resources = [r for r in (resources or []) if isinstance(r, dict)]
    featured = evidence[:_MAX_FEATURED]
    if not featured:
        featured = [{
            "prompt": f"Review the core ideas of {topic_title}.",
            "selected_text": "",
            "correct_text": "",
            "correct_answer_id": "",
            "explanation": "",
            "options": [],
            "question_id": None,
        }]

    notes_excerpt = _clip(topic_notes)
    concepts = _clip(important_concepts, 400)

    lessons = []
    for spec in LEVELS:
        level = spec["level"]
        sections = []

        if level == 1:
            intro = (
                f"Let's revisit **{topic_title}** ({chapter_title} · {course_title}) "
                f"slowly, in plain language{cycle_tag}. In your quiz, some answers "
                "missed the mark — here is exactly where the confusion was and "
                "what the correct idea is."
            )
            sections.append({"type": "explanation", "text": intro})
            for item in featured:
                sections.append({
                    "type": "explanation",
                    "text": (
                        f"**Where you slipped:**\n\n{_evidence_block(item)}\n\n"
                        "Read the correct answer and the explanation once more, then "
                        "cover them and say the idea aloud in your own words."
                    ),
                })
            if concepts:
                sections.append({
                    "type": "explanation",
                    "text": f"**Important concepts to keep in mind:**\n\n{concepts}",
                })
            if notes_excerpt:
                sections.append({
                    "type": "example",
                    "text": f"**From your study notes:**\n\n{notes_excerpt}",
                })
            sections.append({
                "type": "exercise",
                "text": (
                    "**Try it yourself:** pick one question above. Without looking, "
                    "write one sentence explaining why the correct answer is right "
                    "and why your earlier choice was not."
                    + (" This is a fresh review round — explain it differently than last time."
                       if cycle_no > 1 else "")
                ),
            })
        elif level == 2:
            trap_lines = []
            for item in featured:
                trap_lines.append(
                    f"- You chose **{item['selected_text'] or '(no answer)'}**; "
                    f"the correct choice was **{item['correct_text'] or item['correct_answer_id']}**. "
                    + (item["explanation"] or "Compare the two options carefully.")
                )
            sections.append({
                "type": "explanation",
                "text": (
                    f"**{spec['name']} level — spot the trap.**\n\n"
                    "Wrong options are usually *almost* right. For each miss below, "
                    "identify what makes the tempting answer different from the correct one:\n\n"
                    + "\n".join(trap_lines)
                ),
            })
            second = featured[1] if len(featured) > 1 else featured[0]
            sections.append({
                "type": "example",
                "text": (
                    "**Worked comparison:**\n\n"
                    f"Question: {second['prompt']}\n\n"
                    f"- Tempting but incorrect: {second['selected_text'] or '—'}\n"
                    f"- Correct: {second['correct_text'] or second['correct_answer_id']}\n\n"
                    + (second.get("explanation") or "")
                ),
            })
            sections.append({
                "type": "exercise",
                "text": (
                    "**Try it yourself:** for each question above, write one sentence "
                    "describing the *difference* between the tempting answer and the "
                    "correct one — not just which is right."
                ),
            })
        else:
            sections.append({
                "type": "explanation",
                "text": (
                    f"**{spec['name']} level — use it in new situations.**\n\n"
                    f"Mastery means you can apply **{topic_title}** to questions you "
                    "have not seen before. The questions below are the ones you "
                    "missed; now practise explaining each correct answer as if you "
                    "were teaching it to a friend."
                ),
            })
            for item in featured:
                sections.append({
                    "type": "example",
                    "text": (
                        f"**Application prompt:** {item['prompt']}\n\n"
                        f"Correct answer: **{item['correct_text'] or item['correct_answer_id']}** — "
                        + (item.get("explanation") or "")
                    ),
                })
            sections.append({
                "type": "exercise",
                "text": (
                    "**Final exercise:** invent a brand-new example or scenario that "
                    f"uses {topic_title}. Write what the correct answer would be and "
                    "why. If you can do that, you are ready for the retest."
                ),
            })

        # Understanding check: prefer distinct missed questions per level.
        check_item = evidence[(level - 1) % len(evidence)] if evidence else None
        check = _check_from_evidence(check_item) if check_item and check_item.get("options") else None
        if check is None:
            check = {
                "prompt": (
                    f"Quick check: which statement best describes {topic_title}?"
                ),
                "options": [],
                "correct_answer": "",
                "explanation": "",
                "source_question_id": None,
                "unavailable": True,
            }

        lessons.append({
            "level": level,
            "name": spec["name"],
            "tagline": spec["tagline"] + cycle_tag,
            "title": f"{spec['name']}: {topic_title}{cycle_tag}",
            "sections": sections,
            "resources": resources,
            "check": check,
        })
    return lessons
