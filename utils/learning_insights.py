"""Learning insight engines for the Analytics page.

Both features are derived exclusively from the logged-in student's existing
records (assessments, enrollments, topic progress). No writes, no new tables,
no fabricated metrics. Optional Gemini text is used only to phrase summaries;
all detection and recommendations are deterministic and rule-based.
"""

import json

import database.data as db
from utils.ai_provider import call_gemini
from utils.config import get_config_value

# Evidence thresholds (safeguard: never flag weakness on a single miss).
# Accuracy threshold aligns with the 8/10 (80%) topic-mastery passing rule:
# a score below 80% is a failing result and eligible for remedial support.
MIN_MISSES_FOR_WEAK = 2
WEAK_ACCURACY_THRESHOLD = 80.0

# Maps diagnostic assessment track names to course catalog keywords.
# Matching is done against enrolled courses' category + title (lowercased).
_TRACK_KEYWORDS = {
    "python": ("python", "programming"),
    "machine learning": ("machine learning",),
    "ml": ("machine learning",),
    "deep learning": ("deep learning",),
    "llm": ("generative ai", "deep learning"),
    "large language": ("generative ai", "deep learning"),
    "generative ai": ("generative ai",),
    "genai": ("generative ai",),
    "computer vision": ("deep learning", "vision"),
    "nlp": ("generative ai", "deep learning"),
    "mlops": ("engineering", "mlops"),
    "engineering": ("engineering",),
}


def _norm(text):
    return (text or "").strip().lower()


def _track_keywords(assessment_topic):
    topic = _norm(assessment_topic)
    for key, keywords in _TRACK_KEYWORDS.items():
        if key in topic:
            return keywords
    return ()


def _match_enrolled_courses(assessment_topic, enrollments):
    """Return enrolled courses plausibly covering this assessment track.

    Only returns courses whose category/title contains a mapped keyword.
    Returns (matches, certainty) where certainty is 'matched', 'ambiguous',
    or 'none' — callers must surface uncertainty rather than guess.
    """
    keywords = _track_keywords(assessment_topic)
    if not keywords:
        return [], "none"
    matches = []
    for e in enrollments:
        haystack = _norm(f"{e.get('category') or ''} {e.get('title') or ''}")
        if any(k in haystack for k in keywords):
            matches.append(e)
    if not matches:
        return [], "none"
    return matches, ("matched" if len(matches) == 1 else "ambiguous")


def _concept_stats(assessment_details):
    """Aggregate per-concept correctness across all stored attempts.

    Returns {concept: {seen, missed, attempts, samples:[...]}}.
    """
    stats = {}
    for attempt in assessment_details:
        questions = attempt.get("questions") or []
        answers = attempt.get("answers") or []
        if not questions or not answers:
            continue
        for idx, q in enumerate(questions):
            if not isinstance(q, dict):
                continue
            concept = (q.get("topic") or "General").strip() or "General"
            rec = stats.setdefault(concept, {
                "seen": 0, "missed": 0, "attempt_dates": set(), "samples": [],
            })
            rec["seen"] += 1
            correct = idx < len(answers) and answers[idx] == q.get("ans")
            if not correct:
                rec["missed"] += 1
                rec["attempt_dates"].add(attempt.get("taken_at") or "")
                if len(rec["samples"]) < 2:
                    options = q.get("options") or []
                    ans_idx = q.get("ans")
                    rec["samples"].append({
                        "question": q.get("q", ""),
                        "correct_answer": (
                            options[ans_idx]
                            if isinstance(ans_idx, int) and 0 <= ans_idx < len(options)
                            else str(ans_idx)
                        ),
                        "explanation": q.get("expl", ""),
                        "assessment_topic": attempt.get("topic", ""),
                        "taken_at": attempt.get("taken_at", ""),
                    })
    for rec in stats.values():
        rec["attempts"] = len(rec["attempt_dates"])
        rec["attempt_dates"] = sorted(d for d in rec["attempt_dates"] if d)
        rec["accuracy"] = round(
            (rec["seen"] - rec["missed"]) * 100 / rec["seen"], 1
        ) if rec["seen"] else 0.0
    return stats


def _next_pending_item(student_id, enrollment):
    """First incomplete module (legacy) or topic (chapter outline), if any."""
    course_id = enrollment["id"]
    modules = enrollment.get("modules") or []
    completed = set(enrollment.get("completed_modules") or [])
    for module in modules:
        if isinstance(module, dict) and module.get("id") not in completed:
            return f"Module: {module.get('title', 'Untitled')}"
    try:
        outline = db.get_course_outline(course_id, student_id=student_id)
    except Exception:
        return None
    for chapter in outline:
        for topic in chapter.get("topics", []):
            if not topic.get("completed"):
                return f"Topic: {topic.get('title', 'Untitled')} ({chapter.get('title', '')})"
    return None


def _gemini_summary(kind, facts):
    """Optional LLM narrative. Returns None on any failure — callers fall back."""
    api_key = get_config_value("LEARNAI_GEMINI_API_KEY")
    if not api_key:
        return None
    system = (
        "You are LearnAI's learning analyst. Write a concise, encouraging "
        "2-3 sentence summary for a student based ONLY on the facts provided. "
        "Never invent scores, topics, or outcomes."
    )
    prompt = (
        f"Summarize this student's {kind} insights. Facts (JSON):\n{json.dumps(facts)}"
    )
    try:
        text, error = call_gemini(
            api_key=api_key,
            system_prompt=system,
            contents=[{"role": "user", "parts": [{"text": prompt}]}],
        )
    except Exception:
        return None
    return text if not error else None


def detect_knowledge_gaps(student_id, use_gemini=True):
    """Concept-level gap analysis from stored assessment answers."""
    details = db.get_student_assessment_question_details(student_id)
    usable = [a for a in details if a.get("questions") and a.get("answers")]
    if not usable:
        return {
            "insufficient_data": True,
            "insufficient_reason": (
                "No assessment answer data is stored yet. Take a diagnostic "
                "quiz to enable concept-level gap detection."
            ),
            "gaps": [], "watchlist": [], "track_summary": [],
            "gemini_summary": None,
        }

    stats = _concept_stats(usable)
    gaps, watchlist = [], []
    for concept, rec in stats.items():
        entry = {
            "concept": concept,
            "questions_seen": rec["seen"],
            "questions_missed": rec["missed"],
            "attempts_involved": rec["attempts"],
            "accuracy_pct": rec["accuracy"],
            "evidence": f"{rec['missed']} of {rec['seen']} questions missed across {rec['attempts']} attempt(s)",
            "samples": rec["samples"],
        }
        if rec["missed"] >= MIN_MISSES_FOR_WEAK and rec["accuracy"] < WEAK_ACCURACY_THRESHOLD:
            gaps.append(entry)
        elif rec["missed"] >= 1:
            watchlist.append(entry)
    gaps.sort(key=lambda g: (-g["questions_missed"], g["accuracy_pct"]))
    watchlist.sort(key=lambda g: (-g["questions_missed"], g["accuracy_pct"]))

    # Per-track summary (verified performance data)
    track_stats = {}
    for a in usable:
        t = track_stats.setdefault(a["topic"] or "General", {"attempts": 0, "pct_sum": 0.0})
        t["attempts"] += 1
        t["pct_sum"] += a.get("percentage") or 0
    track_summary = [
        {
            "track": topic,
            "attempts": s["attempts"],
            "avg_score_pct": round(s["pct_sum"] / s["attempts"], 1),
        }
        for topic, s in sorted(track_stats.items())
    ]

    facts = {
        "weak_concepts": [g["concept"] for g in gaps[:5]],
        "watch_concepts": [w["concept"] for w in watchlist[:5]],
        "track_scores": track_summary[:8],
    }
    return {
        "insufficient_data": False,
        "insufficient_reason": "",
        "gaps": gaps,
        "watchlist": watchlist,
        "track_summary": track_summary,
        "gemini_summary": _gemini_summary("knowledge gap", facts) if use_gemini else None,
    }


def _course_quiz_topic_stats(attempts):
    """Aggregate per-topic correctness from stored topic-quiz answers.

    Returns {topic_key: {seen, missed, attempt_ids, samples, ...}} where
    topic_key is the course_topic id. Only questions present in the quiz's
    current question bank are counted; answers to removed questions are
    excluded via the helper's unmatched_answers count.
    """
    stats = {}
    for attempt in attempts:
        topic_key = attempt.get("topic_id")
        if topic_key is None:
            continue
        rec = stats.setdefault(topic_key, {
            "topic_id": topic_key,
            "topic_title": attempt.get("topic_title", ""),
            "chapter_title": attempt.get("chapter_title", ""),
            "course_title": attempt.get("course_title", ""),
            "course_id": attempt.get("course_id"),
            "seen": 0, "missed": 0, "attempt_ids": set(),
            "attempt_dates": set(), "samples": [],
        })
        rec["attempt_ids"].add(attempt.get("attempt_id"))
        rec["attempt_dates"].add(attempt.get("attempted_at") or "")
        for q in attempt.get("questions") or []:
            if not isinstance(q, dict):
                continue
            rec["seen"] += 1
            if not q.get("is_correct"):
                rec["missed"] += 1
                if len(rec["samples"]) < 2:
                    rec["samples"].append({
                        "question": q.get("prompt", ""),
                        "selected_answer": q.get("selected_text") or "(no answer)",
                        "correct_answer": q.get("correct_text") or "",
                        "explanation": q.get("explanation", ""),
                        "topic_title": attempt.get("topic_title", ""),
                        "course_title": attempt.get("course_title", ""),
                        "attempted_at": attempt.get("attempted_at", ""),
                    })
    for rec in stats.values():
        rec["attempts"] = len(rec["attempt_ids"])
        rec["attempt_ids"] = sorted(i for i in rec["attempt_ids"] if i is not None)
        rec["attempt_dates"] = sorted(d for d in rec["attempt_dates"] if d)
        rec["accuracy"] = round(
            (rec["seen"] - rec["missed"]) * 100 / rec["seen"], 1
        ) if rec["seen"] else 0.0
    return stats


def detect_course_quiz_weakness(student_id, use_gemini=True):
    """Topic-level weakness detection from stored topic-quiz answers.

    Deterministic and evidence-based: a topic is a confirmed gap only when
    the student missed at least MIN_MISSES_FOR_WEAK questions on it AND
    scored below WEAK_ACCURACY_THRESHOLD accuracy across all recorded
    attempts (aligned with the 8/10 passing rule: <80%). Single misses go
    to a watchlist. Optional Gemini text only phrases the aggregated facts;
    it never changes the findings.
    """
    attempts = db.get_student_topic_quiz_answer_details(student_id)
    # Exclude attempts whose stored answers could not be parsed — counting
    # them as all-missed would fabricate weakness.
    usable = [
        a for a in attempts
        if a.get("questions") and a.get("answers_valid", True)
    ]
    if not usable:
        return {
            "insufficient_data": True,
            "insufficient_reason": (
                "No topic quiz answer data is stored yet. Take a topic quiz "
                "in one of your enrolled courses to enable weakness detection."
            ),
            "gaps": [], "watchlist": [], "topic_summary": [],
            "gemini_summary": None,
        }

    stats = _course_quiz_topic_stats(usable)
    gaps, watchlist = [], []
    for topic_key, rec in stats.items():
        entry = {
            "topic_id": rec["topic_id"],
            "topic": f"{rec['topic_title']} ({rec['course_title']})",
            "topic_title": rec["topic_title"],
            "chapter_title": rec["chapter_title"],
            "course_title": rec["course_title"],
            "questions_seen": rec["seen"],
            "questions_missed": rec["missed"],
            "attempts": rec["attempts"],
            "accuracy_pct": rec["accuracy"],
            "evidence": (
                f"{rec['missed']} of {rec['seen']} questions missed across "
                f"{rec['attempts']} attempt(s)"
            ),
            "samples": rec["samples"],
        }
        if (rec["missed"] >= MIN_MISSES_FOR_WEAK
                and rec["accuracy"] < WEAK_ACCURACY_THRESHOLD):
            gaps.append(entry)
        elif rec["missed"] >= 1:
            watchlist.append(entry)
    gaps.sort(key=lambda g: (-g["questions_missed"], g["accuracy_pct"]))
    watchlist.sort(key=lambda g: (-g["questions_missed"], g["accuracy_pct"]))

    topic_summary = [
        {
            "topic": f"{rec['topic_title']} ({rec['course_title']})",
            "attempts": rec["attempts"],
            "questions_seen": rec["seen"],
            "questions_missed": rec["missed"],
            "accuracy_pct": rec["accuracy"],
        }
        for rec in sorted(
            stats.values(),
            key=lambda r: (-r["missed"], r["accuracy"], r["topic_title"]),
        )
    ]

    facts = {
        "weak_topics": [g["topic"] for g in gaps[:5]],
        "watch_topics": [w["topic"] for w in watchlist[:5]],
        "topic_accuracy": [
            {"topic": t["topic"], "accuracy_pct": t["accuracy_pct"],
             "attempts": t["attempts"]}
            for t in topic_summary[:8]
        ],
    }
    return {
        "insufficient_data": False,
        "insufficient_reason": "",
        "gaps": gaps,
        "watchlist": watchlist,
        "topic_summary": topic_summary,
        "gemini_summary": (
            _gemini_summary("course quiz weakness", facts)
            if use_gemini else None
        ),
    }


def build_learning_path(student_id, use_gemini=True):
    """Personalized roadmap derived from verified performance + enrollments."""
    enrollments = db.get_student_enrollments(student_id)
    details = db.get_student_assessment_question_details(student_id)
    usable = [a for a in details if a.get("questions") and a.get("answers")]

    if not enrollments and not usable:
        return {
            "insufficient_data": True,
            "insufficient_reason": (
                "No enrollments or assessment results yet. Enroll in a course "
                "or take a diagnostic quiz to generate your learning path."
            ),
            "weak_concepts": [], "roadmap": [], "next_step": None,
            "gemini_summary": None,
        }

    stats = _concept_stats(usable)
    weak = [
        {"concept": c, **{k: v for k, v in rec.items() if k != "samples"}}
        for c, rec in stats.items()
        if rec["missed"] >= MIN_MISSES_FOR_WEAK and rec["accuracy"] < WEAK_ACCURACY_THRESHOLD
    ]
    weak.sort(key=lambda w: (-w["missed"], w["accuracy"]))

    # Attach course matches per diagnostic track seen in attempts
    track_matches = {}
    for a in usable:
        topic = a.get("topic") or ""
        if topic and topic not in track_matches:
            matches, certainty = _match_enrolled_courses(topic, enrollments)
            track_matches[topic] = {
                "matches": [m["title"] for m in matches],
                "certainty": certainty,
            }

    # Pending items per enrollment
    course_states = []
    for e in enrollments:
        pending = _next_pending_item(student_id, e)
        course_states.append({
            "course_id": e["id"],
            "title": e["title"],
            "progress_pct": e.get("progress_pct", 0),
            "pending_item": pending,
            "category": e.get("category") or "",
        })
    course_states.sort(key=lambda c: c["progress_pct"])

    # Decide the single next recommended step (evidence-first ordering)
    next_step = None
    weak_course_hit = None
    for w in weak:
        # find a weak concept's parent track -> matched course
        for topic, tm in track_matches.items():
            if tm["certainty"] == "matched" and tm["matches"]:
                weak_course_hit = {"concept": w["concept"], "track": topic,
                                   "course": tm["matches"][0]}
                break
        if weak_course_hit:
            break

    if weak_course_hit:
        next_step = {
            "kind": "revise_weak_concept",
            "text": (
                f"Revise '{weak_course_hit['concept']}' — it was missed in "
                f"{next(w['missed'] for w in weak if w['concept'] == weak_course_hit['concept'])} "
                f"questions. Continue '{weak_course_hit['course']}'."
            ),
            "action": "courses",
            "evidence": "rule-based",
        }
    else:
        for cs in course_states:
            if cs["pending_item"]:
                next_step = {
                    "kind": "continue_course",
                    "text": (
                        f"Continue '{cs['title']}' ({cs['progress_pct']}% complete). "
                        f"Next up: {cs['pending_item']}."
                    ),
                    "action": "courses",
                    "evidence": "rule-based",
                }
                break
    if next_step is None and usable:
        next_step = {
            "kind": "retake_assessment",
            "text": "All enrolled content is complete or pending items are unavailable. Retake a diagnostic quiz to refresh your profile.",
            "action": "assessments",
            "evidence": "rule-based",
        }
    if next_step is None:
        next_step = {
            "kind": "browse_catalog",
            "text": "Enroll in a course or take a diagnostic assessment to begin your personalized path.",
            "action": "courses",
            "evidence": "rule-based",
        }

    # Roadmap: weak-concept revisions first, then pending course items
    roadmap = []
    for w in weak[:3]:
        roadmap.append({
            "step": f"Strengthen '{w['concept']}'",
            "detail": (
                f"Missed {w['missed']} of {w['seen']} questions "
                f"({w['accuracy']}% accuracy) across {w['attempts']} attempt(s)."
            ),
            "action": "courses",
            "evidence": "verified answers",
        })
    for cs in course_states:
        if cs["pending_item"] and len(roadmap) < 6:
            roadmap.append({
                "step": f"Continue '{cs['title']}'",
                "detail": f"{cs['progress_pct']}% complete — next: {cs['pending_item']}.",
                "action": "courses",
                "evidence": "verified progress",
            })
    if usable and len(roadmap) < 6:
        roadmap.append({
            "step": "Retake the weakest diagnostic track",
            "detail": "Refresh mastery after revisions to confirm improvement.",
            "action": "assessments",
            "evidence": "rule-based",
        })

    facts = {
        "weak_concepts": [w["concept"] for w in weak[:5]],
        "next_step": next_step["text"] if next_step else None,
        "courses": [{"title": c["title"], "progress_pct": c["progress_pct"]}
                    for c in course_states],
    }
    return {
        "insufficient_data": False,
        "insufficient_reason": "",
        "weak_concepts": weak,
        "track_matches": track_matches,
        "course_states": course_states,
        "roadmap": roadmap,
        "next_step": next_step,
        "gemini_summary": _gemini_summary("learning path", facts) if use_gemini else None,
    }
