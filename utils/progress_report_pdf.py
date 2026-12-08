"""Generate a professional PDF progress report for the Parents Portal.

Pure reportlab/platypus — no external services, no file I/O. All values come
from the caller (live database rows); nothing is hardcoded.
"""

from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

NAVY = colors.HexColor("#0f172a")
INDIGO = colors.HexColor("#4f46e5")
SLATE = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#f8fafc")
BORDER = colors.HexColor("#e2e8f0")
GREEN = colors.HexColor("#059669")
AMBER = colors.HexColor("#d97706")
RED = colors.HexColor("#dc2626")


def _styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "PT", parent=base["Title"], fontSize=20, textColor=NAVY,
            spaceAfter=2, alignment=1,
        ),
        "subtitle": ParagraphStyle(
            "PS", parent=base["Normal"], fontSize=10, textColor=SLATE,
            alignment=1, spaceAfter=10,
        ),
        "h2": ParagraphStyle(
            "H2", parent=base["Heading2"], fontSize=12.5, textColor=NAVY,
            spaceBefore=14, spaceAfter=6,
        ),
        "body": ParagraphStyle(
            "PB", parent=base["Normal"], fontSize=9.5, textColor=NAVY,
            leading=13, spaceAfter=4,
        ),
        "small": ParagraphStyle(
            "PM", parent=base["Normal"], fontSize=8, textColor=SLATE,
            leading=11,
        ),
        "cell": ParagraphStyle(
            "PC", parent=base["Normal"], fontSize=9, textColor=NAVY, leading=11,
        ),
        "cell_head": ParagraphStyle(
            "PCH", parent=base["Normal"], fontSize=9, textColor=colors.white,
            leading=11, fontName="Helvetica-Bold",
        ),
    }


def _kv_table(rows, styles):
    """Two-column label/value table."""
    data = [
        [Paragraph(f"<b>{k}</b>", styles["cell"]),
         Paragraph(str(v), styles["cell"])]
        for k, v in rows
    ]
    t = Table(data, colWidths=[45 * mm, 125 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), LIGHT_BG),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def build_progress_report_pdf(
    *,
    guardian_name: str,
    student: dict,
    enrollments: list,
    assessments: list,
    academic_health: float,
    health_label: str,
    avg_assessment_score: float,
    total_completed_lessons: int,
    streak: int,
    xp: int,
    chat_message_count: int = 0,
    generated_at: datetime | None = None,
) -> bytes:
    """Return PDF bytes for the official progress report."""
    generated_at = generated_at or datetime.now()
    styles = _styles()
    student_name = student.get("name", "Student")
    student_email = student.get("email", "")

    health_color = GREEN if academic_health >= 75 else (AMBER if academic_health >= 50 else RED)

    story = []

    # Header
    story.append(Paragraph("LearnAI Personalized Learning Platform", styles["subtitle"]))
    story.append(Paragraph("Official Student Progress Report", styles["title"]))
    story.append(Paragraph(
        f"Generated on {generated_at.strftime('%d %B %Y, %H:%M')}",
        styles["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.2, color=INDIGO, spaceAfter=10))

    # Student & guardian information
    story.append(Paragraph("Student &amp; Guardian Information", styles["h2"]))
    info_rows = [
        ("Student Name", student_name),
        ("Student Email", student_email),
        ("Guardian Name", guardian_name or "Guardian"),
        ("Career Goal", student.get("goal") or "Not specified"),
        ("Skill Tier", student.get("skill_level") or "Not specified"),
        ("Member Since", str(student.get("created_at") or "")[:10] or "Not specified"),
    ]
    story.append(_kv_table(info_rows, styles))

    # Performance snapshot
    story.append(Paragraph("Performance Snapshot", styles["h2"]))
    perf_rows = [
        ("Academic Health Index", f"{academic_health} / 100 ({health_label})"),
        ("Quiz Mastery Average", f"{avg_assessment_score}%"),
        ("Completed Lessons", str(total_completed_lessons)),
        ("Active Learning Streak", f"{streak} day{'s' if streak != 1 else ''}"),
        ("Total XP Earned", f"{xp} XP"),
        ("AI Tutor Messages", str(chat_message_count)),
    ]
    perf_table = _kv_table(perf_rows, styles)
    story.append(perf_table)

    # Course completion
    story.append(Paragraph("Course Completion Status", styles["h2"]))
    if enrollments:
        course_data = [[
            Paragraph("<b>Course</b>", styles["cell_head"]),
            Paragraph("<b>Progress</b>", styles["cell_head"]),
            Paragraph("<b>Modules</b>", styles["cell_head"]),
        ]]
        for c in enrollments:
            modules = c.get("modules") or []
            done = len(c.get("completed_modules") or [])
            pct = c.get("progress_pct")
            pct_txt = f"{pct}%" if pct is not None else "—"
            course_data.append([
                Paragraph(str(c.get("title", "Course")), styles["cell"]),
                Paragraph(pct_txt, styles["cell"]),
                Paragraph(f"{done} of {len(modules)}", styles["cell"]),
            ])
        ct = Table(course_data, colWidths=[95 * mm, 30 * mm, 45 * mm])
        ct.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INDIGO),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(ct)
    else:
        story.append(Paragraph("No course enrollments on record.", styles["body"]))

    # Assessment history
    story.append(Paragraph("Diagnostic Assessment History", styles["h2"]))
    if assessments:
        a_data = [[
            Paragraph("<b>Topic</b>", styles["cell_head"]),
            Paragraph("<b>Score</b>", styles["cell_head"]),
            Paragraph("<b>%</b>", styles["cell_head"]),
            Paragraph("<b>Date</b>", styles["cell_head"]),
            Paragraph("<b>Weak Areas</b>", styles["cell_head"]),
        ]]
        for a in assessments:
            a_data.append([
                Paragraph(str(a.get("topic", "Assessment")), styles["cell"]),
                Paragraph(f"{a.get('score', 0)}/{a.get('total', 0)}", styles["cell"]),
                Paragraph(f"{a.get('percentage', 0)}%", styles["cell"]),
                Paragraph(str(a.get("taken_at") or a.get("created_at") or "")[:10] or "—", styles["cell"]),
                Paragraph(str(a.get("weak_areas") or "None"), styles["cell"]),
            ])
        at = Table(a_data, colWidths=[45 * mm, 20 * mm, 15 * mm, 25 * mm, 55 * mm])
        at.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INDIGO),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(at)
    else:
        story.append(Paragraph("No diagnostic assessments on record yet.", styles["body"]))

    story.append(Spacer(1, 10))
    story.append(HRFlowable(width="100%", thickness=0.8, color=BORDER, spaceAfter=8))

    # Advisory
    story.append(Paragraph("Guardian Advisory", styles["h2"]))
    story.append(Paragraph(
        "• Celebrate consistency — regular daily engagement builds lasting "
        "technical discipline.<br/>"
        "• Encourage hands-on review of course examples and notes.<br/>"
        "• Use diagnostic weak-area feedback to target short practice quizzes.<br/>"
        "• This report reflects verified platform records as of the generation date.",
        styles["body"],
    ))
    story.append(Spacer(1, 16))
    story.append(Paragraph(
        f"Report generated by the LearnAI Academic Analytics Engine on "
        f"{generated_at.strftime('%d %B %Y')}. This document is intended for "
        f"guardian use only.",
        styles["small"],
    ))

    buf = __import__("io").BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"LearnAI Progress Report - {student_name}",
        author="LearnAI",
    )
    doc.build(story)
    return buf.getvalue()
