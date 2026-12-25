"""Generate a professional PDF enrollments & progress report for the Admin Portal.

Pure reportlab/platypus — no external services, no file I/O. All values come
from the caller (live database rows via ``db.get_admin_enrollments``);
nothing is hardcoded.
"""

import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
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
            "PC", parent=base["Normal"], fontSize=8.5, textColor=NAVY, leading=11,
        ),
        "cell_head": ParagraphStyle(
            "PCH", parent=base["Normal"], fontSize=8.5, textColor=colors.white,
            leading=11, fontName="Helvetica-Bold",
        ),
        "summary": ParagraphStyle(
            "PSS", parent=base["Normal"], fontSize=10, textColor=NAVY,
            leading=14, spaceAfter=8,
        ),
    }


def _page_footer(canvas_obj, doc):
    canvas_obj.saveState()
    canvas_obj.setFont("Helvetica", 8)
    canvas_obj.setFillColor(SLATE)
    canvas_obj.drawRightString(
        doc.pagesize[0] - 18 * mm, 10 * mm, f"Page {doc.page}"
    )
    canvas_obj.drawString(
        18 * mm, 10 * mm,
        "LearnAI — Student Enrollments & Stored Progress",
    )
    canvas_obj.restoreState()


def _progress_color(pct):
    try:
        value = float(pct)
    except (TypeError, ValueError):
        return "#475569"
    if value >= 75:
        return "#059669"
    if value >= 50:
        return "#d97706"
    return "#dc2626"


def _module_label(completed_modules) -> str:
    if not completed_modules:
        return "0"
    values = [str(v) for v in completed_modules]
    shown = ", ".join(values[:8])
    if len(values) > 8:
        shown += f" (+{len(values) - 8} more)"
    return f"{len(values)} — {shown}"


def build_enrollments_report_pdf(
    enrollments: list,
    generated_at: datetime | None = None,
) -> bytes:
    """Return PDF bytes for the admin enrollments & stored-progress report."""
    generated_at = generated_at or datetime.now()
    styles = _styles()
    rows = list(enrollments or [])

    total_enrollments = len(rows)
    unique_students = len({r.get("student_id") for r in rows})
    unique_courses = len({r.get("course_id") for r in rows})
    pcts = []
    for r in rows:
        try:
            pcts.append(float(r.get("progress_pct")))
        except (TypeError, ValueError):
            continue
    avg_progress = round(sum(pcts) / len(pcts), 1) if pcts else 0.0

    story = []
    story.append(Paragraph("LearnAI Personalized Learning Platform", styles["subtitle"]))
    story.append(Paragraph("Student Enrollments &amp; Stored Progress", styles["title"]))
    story.append(Paragraph(
        f"Generated on {generated_at.strftime('%d %B %Y, %H:%M')}",
        styles["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.2, color=INDIGO, spaceAfter=10))

    story.append(Paragraph("Report Summary", styles["h2"]))
    story.append(Paragraph(
        f"<b>{total_enrollments}</b> enrollment(s) &nbsp;•&nbsp; "
        f"<b>{unique_students}</b> unique student(s) &nbsp;•&nbsp; "
        f"<b>{unique_courses}</b> unique course(s) &nbsp;•&nbsp; "
        f"Average stored progress: <b>{avg_progress}%</b>",
        styles["summary"],
    ))

    story.append(Paragraph("Enrollment Records", styles["h2"]))
    if rows:
        header = [
            Paragraph("<b>Student</b>", styles["cell_head"]),
            Paragraph("<b>Email</b>", styles["cell_head"]),
            Paragraph("<b>Course</b>", styles["cell_head"]),
            Paragraph("<b>Progress</b>", styles["cell_head"]),
            Paragraph("<b>Completed Modules</b>", styles["cell_head"]),
            Paragraph("<b>Enrolled</b>", styles["cell_head"]),
            Paragraph("<b>Last Accessed</b>", styles["cell_head"]),
        ]
        table_data = [header]
        for r in rows:
            pct = r.get("progress_pct")
            pct_txt = f"{pct}%" if pct is not None else "—"
            table_data.append([
                Paragraph(str(r.get("student_name") or "—"), styles["cell"]),
                Paragraph(str(r.get("student_email") or "—"), styles["cell"]),
                Paragraph(str(r.get("course_title") or "—"), styles["cell"]),
                Paragraph(
                    f'<font color="{_progress_color(pct)}">{pct_txt}</font>',
                    styles["cell"],
                ),
                Paragraph(_module_label(r.get("completed_modules")), styles["cell"]),
                Paragraph(str(r.get("enrolled_at") or "—")[:19], styles["cell"]),
                Paragraph(str(r.get("last_accessed") or "—")[:19], styles["cell"]),
            ])
        usable_width = landscape(A4)[0] - 36 * mm
        widths = [
            usable_width * 0.16, usable_width * 0.18, usable_width * 0.20,
            usable_width * 0.08, usable_width * 0.20, usable_width * 0.09,
            usable_width * 0.09,
        ]
        table = Table(table_data, colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INDIGO),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(table)
    else:
        story.append(Paragraph(
            "No student enrollments have been recorded.", styles["body"]))

    story.append(Spacer(1, 16))
    story.append(HRFlowable(width="100%", thickness=0.8, color=BORDER, spaceAfter=8))
    story.append(Paragraph(
        f"Report generated by the LearnAI Admin Portal on "
        f"{generated_at.strftime('%d %B %Y')}. This document reflects "
        f"verified platform enrollment records as of the generation date.",
        styles["small"],
    ))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title="LearnAI Student Enrollments & Stored Progress",
        author="LearnAI",
    )
    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buf.getvalue()
