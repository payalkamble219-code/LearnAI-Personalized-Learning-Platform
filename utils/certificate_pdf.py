"""Generate a downloadable PDF certificate (reportlab, no external services)."""

from io import BytesIO

from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas


def build_certificate_pdf(cert: dict) -> bytes:
    """Return PDF bytes for an issued certificate record."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=landscape(A4))
    w, h = landscape(A4)

    # Double border frame
    pdf.setStrokeColorRGB(0.72, 0.47, 0.02)  # #d97706-ish
    pdf.setLineWidth(3)
    pdf.rect(14 * mm, 14 * mm, w - 28 * mm, h - 28 * mm)
    pdf.setLineWidth(1)
    pdf.rect(18 * mm, 18 * mm, w - 36 * mm, h - 36 * mm)

    cx = w / 2
    y = h - 45 * mm
    pdf.setFont("Helvetica-Bold", 13)
    pdf.setFillColorRGB(0.4, 0.45, 0.55)
    pdf.drawCentredString(cx, y, "LEARNAI ACADEMY OF INTELLIGENT SYSTEMS")
    y -= 16 * mm
    pdf.setFont("Helvetica-Bold", 34)
    pdf.setFillColorRGB(0.05, 0.09, 0.16)
    pdf.drawCentredString(cx, y, "CERTIFICATE OF COMPLETION")
    y -= 12 * mm
    pdf.setFont("Helvetica-Oblique", 12)
    pdf.setFillColorRGB(0.39, 0.45, 0.55)
    pdf.drawCentredString(cx, y, "This hereby certifies and formally acknowledges that")
    y -= 20 * mm
    pdf.setFont("Helvetica-Bold", 30)
    pdf.setFillColorRGB(0.31, 0.27, 0.93)
    name = str(cert.get("student_name") or "")
    pdf.drawCentredString(cx, y, name[:60])
    y -= 14 * mm
    pdf.setStrokeColorRGB(0.8, 0.84, 0.89)
    pdf.setLineWidth(1)
    pdf.line(cx - 70 * mm, y, cx + 70 * mm, y)
    y -= 12 * mm
    pdf.setFont("Helvetica", 13)
    pdf.setFillColorRGB(0.2, 0.26, 0.33)
    pdf.drawCentredString(cx, y, "has successfully fulfilled all rigorous lesson, diagnostic")
    y -= 7 * mm
    pdf.drawCentredString(cx, y, "assessment, and full curriculum requirements for")
    y -= 12 * mm
    pdf.setFont("Helvetica-Bold", 17)
    pdf.setFillColorRGB(0.05, 0.09, 0.16)
    pdf.drawCentredString(cx, y, str(cert.get("course_title") or "")[:80])
    y -= 12 * mm

    if cert.get("exam_result"):
        pdf.setFont("Helvetica-Bold", 11)
        pdf.setFillColorRGB(0.07, 0.39, 0.76)
        pdf.drawCentredString(
            cx, y,
            f"Final Examination: {cert['exam_result']} - "
            f"{cert.get('exam_total_awarded') or 0}/"
            f"{cert.get('exam_total_max') or 70} - "
            f"{cert.get('exam_percentage') or 0}%")
        y -= 10 * mm

    pdf.setFont("Helvetica", 12)
    pdf.setFillColorRGB(0.4, 0.45, 0.55)
    pdf.drawCentredString(cx, y, f"Academic Distinction: {cert.get('grade_honors') or ''}")
    y -= 18 * mm

    # Signatures
    sig_y = 42 * mm
    pdf.setFont("Helvetica-Oblique", 15)
    pdf.setFillColorRGB(0.12, 0.16, 0.24)
    pdf.drawCentredString(cx - 80 * mm, sig_y + 12 * mm, "Dr. Sarah Jenkins")
    pdf.drawCentredString(cx + 80 * mm, sig_y + 12 * mm, "Prof. Rajesh Sharma")
    pdf.setStrokeColorRGB(0.58, 0.64, 0.72)
    pdf.line(cx - 95 * mm, sig_y + 8 * mm, cx - 65 * mm, sig_y + 8 * mm)
    pdf.line(cx + 65 * mm, sig_y + 8 * mm, cx + 95 * mm, sig_y + 8 * mm)
    pdf.setFont("Helvetica-Bold", 8)
    pdf.setFillColorRGB(0.4, 0.45, 0.55)
    pdf.drawCentredString(cx - 80 * mm, sig_y + 4 * mm, "DIRECTOR OF CURRICULUM")
    pdf.drawCentredString(cx + 80 * mm, sig_y + 4 * mm, "FACULTY ACADEMIC LEAD")

    # Seal
    pdf.setStrokeColorRGB(0.72, 0.47, 0.02)
    pdf.setLineWidth(2)
    pdf.circle(cx, sig_y + 34 * mm, 11 * mm)
    pdf.setFont("Helvetica-Bold", 7)
    pdf.drawCentredString(cx, sig_y + 34 * mm, "LEARNAI")
    pdf.drawCentredString(cx, sig_y + 31.5 * mm, "SEAL")

    # Footer
    pdf.setFont("Helvetica", 8)
    pdf.setFillColorRGB(0.58, 0.64, 0.72)
    pdf.drawString(24 * mm, 14 * mm,
                   f"Verified Credential ID: {cert.get('certificate_code') or ''}")
    pdf.drawRightString(w - 24 * mm, 14 * mm,
                         f"Issued: {cert.get('issue_date') or ''}   "
                         f"Integrity Hash: {str(cert.get('verification_hash') or '')[:24]}")

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
